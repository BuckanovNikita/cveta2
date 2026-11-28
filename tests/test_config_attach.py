"""Attaching a personal file to a global file: empty leftovers go, other leftovers are refused by count."""

from pathlib import Path

import pytest

from cveta2.adapters.config.project import (
    attach_existing_project_config,
    attach_project_config,
    read_config,
)
from cveta2.domain.managed.models import ManagedError, MigrationRequired
from cveta2.interfaces.cli import CliApp
from tests.helpers import write_config_yaml
from tests.legacy_layouts import CURRENT_LAYOUTS, TEAM_FILE, write_layout, write_team


def test_empty_legacy_sections_and_an_empty_address_are_removed_on_attach(tmp_path: Path) -> None:
    path = write_config_yaml(
        tmp_path / "config.yaml",
        cvat={"host": "", "organization": "", "username": "alice"},
        sync_roots={},
        ignore={},
        clearml=None,
        projects={},
        datasets={},
    )
    team = write_team(tmp_path)
    attach_existing_project_config(path, team)
    assert read_config(path) == {
        "cvat": {"username": "alice"},
        "schema_version": 1,
        "global_config": str(team.resolve()),
    }


def test_setup_global_config_attaches_a_v0_15_1_file_with_an_empty_host(tmp_path: Path) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS["v0.15.1-empty-host"])
    team = tmp_path / TEAM_FILE
    team_bytes = team.read_bytes()
    CliApp().run(["setup", "--config", str(path), "--global-config", str(team)])
    assert read_config(path) == {
        "cvat": {"username": "SENTINEL_LOGIN", "password": "SENTINEL_PASSWORD"},
        "schema_version": 1,
        "global_config": str(team.resolve()),
    }
    assert team.read_bytes() == team_bytes


def test_other_leftovers_are_refused_by_count_without_naming_migrate_config(tmp_path: Path) -> None:
    path = write_config_yaml(
        tmp_path / "config.yaml",
        cvat={"username": "alice", "sentinel_setting": True},
        sentinel_section={"k": 1},
        other_section=1,
    )
    before = path.read_bytes()
    with pytest.raises(ManagedError) as caught:
        attach_existing_project_config(path, write_team(tmp_path))
    message = str(caught.value)
    assert not isinstance(caught.value, MigrationRequired)
    assert str(path) in message
    assert "2 unknown top-level sections" in message
    assert "1 unknown cvat setting" in message
    assert "migrate-config" not in message
    assert "sentinel" not in message
    assert path.read_bytes() == before


def test_python_attach_names_a_non_empty_personal_address(tmp_path: Path) -> None:
    path = write_config_yaml(tmp_path / "config.yaml", cvat={"host": "https://sentinel-host.invalid", "username": "a"})
    with pytest.raises(ManagedError) as caught:
        attach_project_config(path, write_team(tmp_path))
    assert "cvat.host/cvat.organization" in str(caught.value)
    assert "sentinel-host" not in str(caught.value)
    assert "migrate-config" not in str(caught.value)
