"""Tests for the ``cache_folders`` key of the global configuration and its pure layout."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import pytest

from cveta2.adapters.config.cache_locations import (
    CacheLocations,
    leftover_personal_cache_paths,
    personal_cache_paths,
    resolve_cache_locations,
    warn_ignored_personal_paths,
)
from cveta2.adapters.config.project import load_global_config, read_config, write_shared_project_fields
from cveta2.composition.files import open_cache_folders
from cveta2.domain.cache import CACHE_SCHEMA_VERSION
from cveta2.domain.cache_folders import project_images_relpath, project_tasks_relpath
from cveta2.domain.managed.models import (
    CvatIdentity,
    ManagedError,
    ProjectConfig,
    definition_fingerprint,
    source_fingerprint,
)
from cveta2.domain.managed.overrides import LocalOverrides, apply_local_overrides
from tests.helpers import CFG, write_config_yaml, write_split_config_yaml

if TYPE_CHECKING:
    from collections.abc import Mapping


def _team(tmp_path: Path, **top: object) -> Path:
    return write_config_yaml(
        tmp_path / "team.yaml",
        schema_version=1,
        cvat={"host": "https://cvat.example", "organization": "my-team"},
        projects={},
        **top,
    )


def test_cache_folders_accepts_absolute_distinct_paths(tmp_path: Path) -> None:
    team = _team(tmp_path, cache_folders=["/mnt/disk01/cveta2-cache", "/mnt/disk02/cveta2-cache"])
    assert load_global_config(tmp_path / "config.yaml", team).cache_folders == [
        "/mnt/disk01/cveta2-cache",
        "/mnt/disk02/cveta2-cache",
    ]


@pytest.mark.parametrize(
    "folders",
    [
        ["relative/cache"],
        ["~/cache"],
        ["/mnt/./c"],
        ["/mnt/../c"],
        ["/mnt/c", "/mnt/c/"],
        ["/mnt/c", "//mnt/c"],
        ["/mnt/c", "/mnt/c/sub"],
        ["/mnt/c/sub", "/mnt/c"],
    ],
)
def test_cache_folders_rejects_invalid_entries(tmp_path: Path, folders: list[str]) -> None:
    team = _team(tmp_path, cache_folders=folders)
    with pytest.raises(ManagedError) as caught:
        load_global_config(tmp_path / "config.yaml", team)
    assert "fields: cache_folders" in str(caught.value)
    # ADR 0004: the diagnostic names the key, never an entry.
    assert not any(folder.strip("/") in str(caught.value) for folder in folders)


@pytest.mark.parametrize("folders", [["/"], ["//"], ["/mnt/c", "/"]])
def test_cache_folders_rejects_the_filesystem_root(tmp_path: Path, folders: list[str]) -> None:
    team = _team(tmp_path, cache_folders=folders)
    with pytest.raises(ManagedError) as caught:
        load_global_config(tmp_path / "config.yaml", team)
    assert "fields: cache_folders" in str(caught.value)


@pytest.mark.parametrize("value", [None, []])
def test_cache_folders_null_or_empty_means_not_configured(tmp_path: Path, value: object) -> None:
    assert load_global_config(tmp_path / "config.yaml", _team(tmp_path, cache_folders=value)).cache_folders == []


def test_cache_folders_sibling_with_common_prefix_is_not_nested(tmp_path: Path) -> None:
    team = _team(tmp_path, cache_folders=["/mnt/c", "/mnt/cc"])
    assert load_global_config(tmp_path / "config.yaml", team).cache_folders == ["/mnt/c", "/mnt/cc"]


def test_global_file_without_cache_folders_serializes_unchanged(tmp_path: Path) -> None:
    team = _team(tmp_path)
    write_shared_project_fields(tmp_path / "config.yaml", {}, settings={"local_overrides": True}, global_path=team)
    assert "cache_folders" not in read_config(team)
    assert "cache_folders" not in ProjectConfig(cvat=CvatIdentity(host="https://cvat.example")).model_dump()


def test_fingerprints_ignore_cache_folders() -> None:
    config = ProjectConfig.model_validate(
        {
            "cvat": {"host": "https://cvat.example"},
            "projects": {"main": {"id": 12}},
            "datasets": {
                "d": {
                    "sources": [{"name": "main", "type": "cvat", "project": "main"}],
                    "clearml": {"project": "P", "dataset": "D"},
                    "api_url": "https://classes.example/api",
                }
            },
        }
    )
    with_folders = config.model_copy(update={"cache_folders": ["/mnt/disk01/cveta2-cache"]})
    definition = config.datasets["d"]
    assert definition_fingerprint(config, definition) == definition_fingerprint(with_folders, definition)
    assert source_fingerprint(config, definition) == source_fingerprint(with_folders, definition)


def test_local_overrides_keep_cache_folders() -> None:
    config = ProjectConfig.model_validate(
        {
            "local_overrides": True,
            "cvat": {"host": "https://cvat.example"},
            "cache_folders": ["/mnt/disk01/cveta2-cache"],
            "projects": {
                "main": {
                    "id": 12,
                    "publication": {
                        "clearml": {"project": "P", "dataset": "D"},
                        "api_url": "https://classes.example/api",
                    },
                }
            },
        }
    )
    overrides = LocalOverrides.model_validate({"projects": {"main": {"publication": {"clearml": {"dataset": "mine"}}}}})
    assert apply_local_overrides(config, overrides).cache_folders == ["/mnt/disk01/cveta2-cache"]


def test_project_images_relpath_encodes_components() -> None:
    assert project_images_relpath("my-team", "Retail/shelves", 7) == PurePosixPath("images/my-team/Retail%2Fshelves.7")
    assert project_images_relpath("", "x", 3) == PurePosixPath("images/%empty/x.3")
    assert project_images_relpath("o", "..", 4) == PurePosixPath("images/o/%2E%2E.4")


def test_project_tasks_relpath_is_per_schema_version() -> None:
    assert project_tasks_relpath(12) == PurePosixPath(f"task_annotations/v{CACHE_SCHEMA_VERSION}/project_12")
    assert project_tasks_relpath(12, schema_version=7) == PurePosixPath("task_annotations/v7/project_12")


def test_split_config_helper_writes_global_sections(tmp_path: Path) -> None:
    personal = write_split_config_yaml(
        tmp_path / "config.yaml",
        project_ids={"proj": 5},
        global_sections={"cache_folders": ["/mnt/disk01/cveta2-cache"]},
    )
    assert load_global_config(personal).cache_folders == ["/mnt/disk01/cveta2-cache"]


def _attached(tmp_path: Path, folders: list[str] | None, **sections: object) -> Path:
    top: dict[str, object] = {} if folders is None else {"cache_folders": folders}
    return write_split_config_yaml(
        tmp_path / "config.yaml",
        project_ids={"proj": 5},
        cvat={"organization": "my-team"},
        global_sections=top,
        **sections,
    )


def test_resolve_reads_folders_and_organization(tmp_path: Path) -> None:
    personal = _attached(tmp_path, ["/mnt/a", "/mnt/b"])
    assert resolve_cache_locations(personal) == CacheLocations(
        folders=(Path("/mnt/a"), Path("/mnt/b")), organization="my-team", ignored_personal_paths=()
    )


def test_resolve_without_key_is_not_configured(tmp_path: Path) -> None:
    locations = resolve_cache_locations(_attached(tmp_path, None, cache={"images_root": "/x"}))
    assert locations.folders == ()
    assert locations.configured is False
    assert locations.ignored_personal_paths == ()


def test_resolve_for_a_standalone_personal_file(test_config: Path) -> None:
    assert resolve_cache_locations(test_config) == CacheLocations(
        folders=(), organization="", ignored_personal_paths=()
    )


def test_resolve_follows_flag_and_environment_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    personal = _attached(tmp_path, None)
    other = write_config_yaml(
        tmp_path / "other.yaml", schema_version=1, cvat={"host": CFG.host}, projects={}, cache_folders=["/mnt/x"]
    )
    assert resolve_cache_locations(personal, other).folders == (Path("/mnt/x"),)
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(other))
    assert resolve_cache_locations(personal).folders == (Path("/mnt/x"),)


def test_project_image_dirs_use_given_or_global_organization(tmp_path: Path) -> None:
    locations = resolve_cache_locations(_attached(tmp_path, ["/mnt/a"]))
    assert locations.configured is True
    assert locations.project_image_dirs("proj", 5) == (Path("/mnt/a/images/my-team/proj.5"),)
    assert locations.project_image_dirs("proj", 5, organization="") == (Path("/mnt/a/images/%empty/proj.5"),)


def test_project_image_dirs_cover_every_folder_in_list_order(tmp_path: Path) -> None:
    locations = resolve_cache_locations(_attached(tmp_path, ["/mnt/b", "/mnt/a"]))
    assert locations.project_image_dirs("proj", 5, organization="other") == (
        Path("/mnt/b/images/other/proj.5"),
        Path("/mnt/a/images/other/proj.5"),
    )


def test_ignored_personal_paths_count_only_nonempty_values() -> None:
    assert personal_cache_paths({"cache": {"images_root": ""}, "image_cache": {}}) == ()
    raw: Mapping[object, object] = {
        "cache": {"images_root": "/x", "projects": {"p": {"tasks_root": "/t"}}},
        "image_cache": {"p1": "/a", "p2": "/b", "p3": "/c"},
    }
    assert personal_cache_paths(raw) == (
        ("cache.images_root", 1),
        ("cache.projects.*.tasks_root", 1),
        ("image_cache", 3),
    )


def test_personal_cache_paths_keep_the_fixed_order_and_skip_odd_sections() -> None:
    raw: Mapping[object, object] = {
        "image_cache": {"p1": "/a", "p2": ""},
        "cache": {
            "tasks_root": "/t",
            "images_root": "/i",
            "projects": {"p": {"images_root": "/a"}, "q": {"images_root": "/b", "tasks_root": None}, "r": "odd"},
        },
    }
    assert personal_cache_paths(raw) == (
        ("cache.images_root", 1),
        ("cache.tasks_root", 1),
        ("cache.projects.*.images_root", 2),
        ("image_cache", 1),
    )
    assert personal_cache_paths({"cache": "odd", "image_cache": ["odd"]}) == ()
    assert personal_cache_paths({"cache": {"projects": ["odd"]}}) == ()


def test_resolve_lists_ignored_personal_paths_with_folders(tmp_path: Path) -> None:
    personal = _attached(tmp_path, ["/mnt/a"], cache={"images_root": "/x"})
    assert resolve_cache_locations(personal).ignored_personal_paths == (("cache.images_root", 1),)


def test_leftover_paths_never_load_the_global_file_without_personal_paths(tmp_path: Path) -> None:
    personal = _attached(tmp_path, ["/mnt/a"])
    personal.with_name("config-projects.yaml").write_text("not: [valid", encoding="utf-8")
    assert leftover_personal_cache_paths(personal, None) == ()


def test_leftover_paths_are_the_ignored_paths_of_the_selected_global_file(tmp_path: Path) -> None:
    personal = _attached(tmp_path, ["/mnt/a"], image_cache={"proj": "/x"})
    assert leftover_personal_cache_paths(personal, None) == (("image_cache", 1),)
    without_folders = write_config_yaml(tmp_path / "other.yaml", schema_version=1, cvat={"host": CFG.host}, projects={})
    assert leftover_personal_cache_paths(personal, without_folders) == ()


def test_ignored_warning_names_keys_not_values(capture_logs: list[str]) -> None:
    warn_ignored_personal_paths((("cache.images_root", 1), ("image_cache", 3)))
    assert len(capture_logs) == 1
    assert "cache.images_root" in capture_logs[0]
    assert "image_cache (3)" in capture_logs[0]
    assert "/x" not in capture_logs[0]


def test_ignored_warning_is_silent_without_paths(capture_logs: list[str]) -> None:
    warn_ignored_personal_paths(())
    assert capture_logs == []


def test_open_cache_folders_is_none_without_folders(tmp_path: Path) -> None:
    assert open_cache_folders(_attached(tmp_path, None)) is None


def test_open_cache_folders_returns_the_configured_roots(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    folders = open_cache_folders(_attached(tmp_path, [str(tmp_path / "a")]))
    assert folders is not None
    assert folders.roots == (tmp_path / "a",)


def test_open_cache_folders_uses_given_locations_without_reading_configuration(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    locations = CacheLocations(folders=(tmp_path / "absent",), organization="", ignored_personal_paths=())
    folders = open_cache_folders(tmp_path / "no-such-config.yaml", stale_hint=True, locations=locations)
    assert folders is not None
    assert folders.roots == (tmp_path / "absent",)
    assert len([m for m in capture_logs if str(tmp_path / "absent") in m and "fetch --force" in m]) == 1
