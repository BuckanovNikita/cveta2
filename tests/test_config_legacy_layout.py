"""Detection of older personal layouts and the Python API refusal."""

import stat
from pathlib import Path

import pytest

import cveta2
from cveta2.adapters.config.project import GlobalConfigAsPersonalError, legacy_layout
from cveta2.adapters.config.settings import CvatConfig
from cveta2.domain.managed.models import ManagedError, MigrationRequired
from tests.legacy_layouts import (
    CURRENT_LAYOUTS,
    GLOBAL_AS_PERSONAL,
    ODD_KEYS_ONLY,
    OLD_LAYOUTS,
    SENTINELS,
    TEAM_FILE,
    write_layout,
    write_team,
)


@pytest.mark.parametrize("name", ["v0.1.0", "v0.2.0", "v0.11.0", "v0.11-int-key-duplicate-cvat"])
def test_single_file_releases_are_marker_m1(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS[name])
    assert legacy_layout(path.read_bytes()) == "mixed"


@pytest.mark.parametrize("name", ["v0.13.0-attached", "unversioned-project-config"])
def test_project_config_releases_are_marker_m2(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS[name])
    assert legacy_layout(path.read_bytes()) == "project_config"


@pytest.mark.parametrize("name", sorted(CURRENT_LAYOUTS))
def test_current_layouts_carry_no_marker(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    assert legacy_layout(path.read_bytes()) is None


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"cvat: [\n",
        b"- a\n",
        b"7\n",
        b"\xff\xfe",
        b"sync_roots: {p: x}\nnote: 2024-13-45\n",  # `yaml.safe_load` raises ValueError
        b"sync_roots: {p: x}\nnote: " + b"[" * 5000 + b"]" * 5000 + b"\n",  # `yaml.safe_load` raises RecursionError
    ],
    ids=["empty", "broken", "sequence", "scalar", "not-utf8", "invalid-date", "deep-nesting"],
)
def test_unparsable_or_non_mapping_content_carries_no_marker(content: bytes) -> None:
    assert legacy_layout(content) is None


def test_an_unversioned_global_file_with_projects_is_never_a_marker() -> None:
    content = b"cvat: {host: https://team-cvat.example}\nprojects:\n  main: {id: 12}\n"
    assert legacy_layout(content) is None


@pytest.mark.parametrize("name", GLOBAL_AS_PERSONAL)
def test_python_api_refuses_a_global_file_as_personal_without_the_migrate_hint(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    before = path.read_bytes()
    with pytest.raises(GlobalConfigAsPersonalError) as caught:
        cveta2.list_datasets(config_path=path)
    assert not isinstance(caught.value, MigrationRequired)
    assert str(path) in str(caught.value)
    assert "--migrate-config" not in str(caught.value)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["config.yaml"]


@pytest.mark.parametrize("name", sorted(ODD_KEYS_ONLY))
def test_odd_keys_alone_keep_the_strict_reader_error_in_the_python_api(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    before = path.read_bytes()
    with pytest.raises(ManagedError, match="unique strings") as caught:
        cveta2.list_datasets(config_path=path)
    assert not isinstance(caught.value, MigrationRequired | GlobalConfigAsPersonalError)
    assert f"{path}, {ODD_KEYS_ONLY[name]}" in str(caught.value)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["config.yaml"]


@pytest.mark.parametrize("name", sorted(OLD_LAYOUTS))
def test_python_api_refuses_an_old_file_without_rewriting_it(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS[name])
    before = path.read_bytes()
    with pytest.raises(MigrationRequired) as caught:
        cveta2.list_datasets(config_path=path)
    assert "cveta2 setup --migrate-config" in str(caught.value)
    assert not any(sentinel in str(caught.value) for sentinel in SENTINELS)
    assert path.read_bytes() == before
    assert {p.name for p in tmp_path.iterdir()} <= {"config.yaml", TEAM_FILE}


@pytest.mark.parametrize("name", sorted(OLD_LAYOUTS))
def test_cvat_config_from_file_refuses_an_old_file_without_touching_it(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS[name])
    path.chmod(0o644)
    before = path.read_bytes()
    with pytest.raises(MigrationRequired):
        CvatConfig.from_file(path)
    assert path.read_bytes() == before
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_python_api_refuses_an_old_file_selected_with_a_global_file(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    team = write_team(tmp_path)
    with pytest.raises(MigrationRequired):
        cveta2.list_datasets(config_path=path, project_config=team)


def test_a_versioned_file_with_duplicate_keys_keeps_todays_error(tmp_path: Path) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS["versioned-duplicate-key"])
    with pytest.raises(ManagedError, match="unique strings") as caught:
        cveta2.list_datasets(config_path=path)
    assert not isinstance(caught.value, MigrationRequired)


@pytest.mark.parametrize(
    ("name", "fragment"),
    [("schema-2-project-config", "schema_version"), ("v0.17-unknown-key", "unsupported/shared sections")],
)
def test_current_layout_errors_are_unchanged(tmp_path: Path, name: str, fragment: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    with pytest.raises(ManagedError, match=fragment) as caught:
        cveta2.list_datasets(config_path=path)
    assert not isinstance(caught.value, MigrationRequired)


def test_python_api_does_not_refuse_an_m3_file(tmp_path: Path) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS["v0.17-attached"])
    team = tmp_path / TEAM_FILE
    team.write_text(team.read_text(encoding="utf-8") + f"cache_folders: [{tmp_path / 'f'}]\n", encoding="utf-8")
    before = path.read_bytes()
    assert legacy_layout(before) is None
    cveta2.list_datasets(config_path=path)
    assert path.read_bytes() == before
