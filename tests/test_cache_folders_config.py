"""Tests for the ``cache_folders`` key of the global configuration and its pure layout."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

from cveta2.adapters.config.project import load_global_config, read_config, write_shared_project_fields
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
from tests.helpers import write_config_yaml, write_split_config_yaml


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
