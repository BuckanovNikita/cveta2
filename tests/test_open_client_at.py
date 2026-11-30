"""Opening a CVAT client at an explicit address, before the global file exists."""

from pathlib import Path
from unittest.mock import call, patch

import pytest

from cveta2.adapters.config.settings import CvatConfig, NetworkConfig
from cveta2.domain.configuration.models import ConfigurationError, CvatIdentity
from cveta2.domain.models import ProjectInfo
from cveta2.interfaces.commands._bootstrap import open_client_at
from tests.helpers import listing_api, patch_cli_client, recording_factory, write_config_yaml

_HOST = "https://cvat.example.com"
_ORG = "my-team"
_OTHER = "https://old.example.com"
_IDENTITY = CvatIdentity(host=_HOST, organization=_ORG)


@pytest.fixture(autouse=True)
def _no_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")


def _personal(tmp_path: Path, **top: object) -> Path:
    cvat = {"username": "alice", "password": "private", "request_timeout": 30}
    return write_config_yaml(tmp_path / "config.yaml", cvat=cvat, **top)


def _enter(cfg: Path) -> CvatConfig:
    seen: list[CvatConfig] = []
    factory = recording_factory(listing_api(ProjectInfo(id=1, name="a")), seen)
    with patch_cli_client(factory=factory), open_client_at(cfg, _IDENTITY) as client:
        assert client.list_projects() == [ProjectInfo(id=1, name="a")]
    [entered] = seen
    return entered


def test_open_client_at_uses_the_address_and_personal_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVAT_PASSWORD", "env-secret")
    entered = _enter(_personal(tmp_path))
    assert (entered.host, entered.organization) == (_HOST, _ORG)
    assert (entered.username, entered.password, entered.request_timeout) == ("alice", "env-secret", 30)


def test_open_client_at_ignores_a_selected_global_file_that_does_not_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    absent = tmp_path / "absent.yaml"
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(absent))
    assert _enter(_personal(tmp_path)).host == _HOST
    assert not absent.exists()


def _attached_file(tmp_path: Path, kind: str) -> Path:
    """Write the global file the personal file is attached to; only ``other-server`` can be read."""
    path = tmp_path / "attached.yaml"
    if kind == "other-server":
        write_config_yaml(path, schema_version=1, cvat={"host": _OTHER, "organization": "x"}, projects={})
    elif kind == "invalid-yaml":
        path.write_text("cvat: [unclosed\n", encoding="utf-8")
    elif kind == "directory":
        path.mkdir()
    return path


@pytest.mark.parametrize("kind", ["other-server", "invalid-yaml", "directory", "absent"])
def test_open_client_at_never_reads_the_attached_global_file(tmp_path: Path, kind: str) -> None:
    # Any reader that follows the attachment fails on three of the four files.
    cfg = _personal(tmp_path, schema_version=1, global_config=str(_attached_file(tmp_path, kind)))
    entered = _enter(cfg)
    assert (entered.host, entered.organization) == (_HOST, _ORG)


def test_open_client_at_applies_the_personal_timeout_and_network_settings(tmp_path: Path) -> None:
    cfg = _personal(tmp_path, network={"cvat_workers": 2})
    with (
        patch("cveta2.interfaces.commands._bootstrap.configure_data_timeout") as timeout,
        patch("cveta2.interfaces.commands._bootstrap.configure_network") as network,
    ):
        _enter(cfg)
    assert timeout.call_args_list == [call(30)]
    [applied] = network.call_args_list
    [settings] = applied.args
    assert isinstance(settings, NetworkConfig)
    assert settings.cvat_workers == 2


def test_open_client_at_ignores_the_environment_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVAT_HOST", _OTHER)
    monkeypatch.setenv("CVAT_ORGANIZATION", "x")
    entered = _enter(_personal(tmp_path))
    assert (entered.host, entered.organization) == (_HOST, _ORG)


def test_for_address_takes_credentials_from_the_file_then_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVAT_USERNAME", "bob")
    cfg = _personal(tmp_path)
    loaded = CvatConfig.for_address(cfg, _IDENTITY)
    assert (loaded.host, loaded.organization, loaded.username, loaded.password) == (_HOST, _ORG, "bob", "private")
    assert loaded.source_path == cfg


def test_personal_network_settings_ignore_the_global_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _personal(tmp_path, network={"cvat_workers": 2})
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(tmp_path / "absent.yaml"))
    assert NetworkConfig.resolve(cfg, personal_only=True).cvat_workers == 2
    with pytest.raises(ConfigurationError, match="Cannot read configuration"):
        NetworkConfig.resolve(cfg)
