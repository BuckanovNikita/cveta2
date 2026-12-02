"""The global configuration owns CVAT identity in the current personal layout."""

from pathlib import Path

import pytest

from cveta2.adapters.config.settings import CvatConfig
from tests.helpers import write_config_yaml
from tests.legacy_layouts import write_team


@pytest.mark.parametrize("selection", ["flag", "environment"])
def test_retired_environment_names_do_not_override_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selection: str
) -> None:
    team = write_team(tmp_path)
    path = write_config_yaml(tmp_path / "config.yaml", schema_version=2, global_config=str(team), cvat={})
    monkeypatch.setenv("CVAT_HOST", "https://unreachable.invalid")
    monkeypatch.setenv("CVAT_ORGANIZATION", "obsolete")
    monkeypatch.setenv("CVETA2_PROJECT_CONFIG", str(tmp_path / "missing.yaml"))
    monkeypatch.setenv("CVETA2_CLEARML", "obsolete")
    monkeypatch.setenv("CVAT_USERNAME", "env-user")
    monkeypatch.setenv("CVAT_PASSWORD", "env-password")
    if selection == "environment":
        monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    before = path.read_bytes()
    cfg = CvatConfig.load(path, project_path=team if selection == "flag" else None)
    assert (cfg.host, cfg.organization) == ("https://team-cvat.example", "team")
    assert (cfg.username, cfg.password) == ("env-user", "env-password")
    assert path.read_bytes() == before


@pytest.mark.parametrize("old_host", ["https://old.example", None])
def test_selected_server_cannot_inherit_another_servers_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_host: str | None
) -> None:
    old = tmp_path / "previous.yaml"
    if old_host:
        write_config_yaml(old, cvat={"host": old_host})
    new = write_config_yaml(tmp_path / "selected.yaml", cvat={"host": "https://selected.example"})
    path = write_config_yaml(
        tmp_path / "personal.yaml",
        schema_version=2,
        global_config=old.name,
        cvat={"username": "previous-login", "password": "previous-secret"},
    )
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(new))
    result = CvatConfig.load(path)
    assert (result.host, result.username, result.password) == ("https://selected.example", None, None)
    monkeypatch.setenv("CVAT_USERNAME", "fresh-user")
    monkeypatch.setenv("CVAT_PASSWORD", "fresh-password")
    assert CvatConfig.load(path).require_credentials().password == "fresh-password"
