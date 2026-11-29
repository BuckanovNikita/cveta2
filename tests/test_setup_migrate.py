"""``setup --migrate-config`` reports the pre-flight migration and attaches a named global file."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest

from cveta2.composition.configuration import read_config
from cveta2.interfaces.cli import CliApp
from tests.helpers import write_config_yaml
from tests.legacy_layouts import CURRENT_LAYOUTS, OLD_LAYOUTS, TEAM, TEAM_FILE, write_layout, write_team

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.usefixtures("isolated_config_path")
def test_migrate_config_reports_migrated_then_nothing_to_migrate_without_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.11.0"])
    CliApp().run(["setup", "--migrate-config"])
    # The pre-flight summary also says "переведена" but names the backup; the report does not.
    reports = [m for m in capture_info_logs if "переведена" in m and "pre-migration" not in m]
    assert len(reports) == 1
    assert str(path.resolve()) in reports[0]
    assert "sync_roots" not in read_config(path)
    capture_info_logs.clear()
    CliApp().run(["setup", "--migrate-config"])
    assert any("переводить нечего" in m for m in capture_info_logs)


@pytest.mark.usefixtures("isolated_config_path")
def test_migrate_config_with_a_global_file_migrates_and_attaches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    team = write_team(tmp_path)
    CliApp().run(["setup", "--migrate-config", "--global-config", str(team)])
    raw = read_config(path)
    assert (raw["schema_version"], raw["global_config"]) == (1, str(team.resolve()))
    assert "host" not in cast("dict[str, object]", raw["cvat"])
    assert any("Общая конфигурация подключена" in m for m in capture_info_logs)
    assert team.read_text(encoding="utf-8") == TEAM


def test_migrate_config_on_a_current_file_attaches_like_global_config(
    isolated_config_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")
    path = write_config_yaml(isolated_config_path, cvat={"username": "alice"})
    team = write_team(tmp_path)
    CliApp().run(["setup", "--migrate-config", "--global-config", str(team)])
    assert read_config(path) == {
        "cvat": {"username": "alice"},
        "schema_version": 1,
        "global_config": str(team.resolve()),
    }


@pytest.mark.usefixtures("isolated_config_path")
def test_migrate_config_reports_the_m3_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")
    path = write_layout(tmp_path, CURRENT_LAYOUTS["v0.17-attached"])
    team = tmp_path / TEAM_FILE
    team.write_text(team.read_text(encoding="utf-8") + f"cache_folders: [{tmp_path / 'f'}]\n", encoding="utf-8")
    CliApp().run(["setup", "--migrate-config"])
    # The pre-flight summary shares the fragment but names the backup; the report does not.
    reports = [m for m in capture_info_logs if "удалены личные пути кэша" in m and "pre-migration" not in m]
    assert len(reports) == 1
    assert str(path.resolve()) in reports[0]
    assert not any("переведена в текущий формат" in m for m in capture_info_logs)
    assert "cache" not in read_config(path)
