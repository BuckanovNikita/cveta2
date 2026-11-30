"""A leftover personal CVAT address yields to the selected global configuration."""

from pathlib import Path

import pytest

from cveta2.adapters.config.settings import CvatConfig
from cveta2.domain.configuration.models import ConfigurationError
from tests.helpers import write_config_yaml
from tests.legacy_layouts import write_team


def _personal(tmp_path: Path, cvat: dict[str, object]) -> Path:
    return write_config_yaml(tmp_path / "config.yaml", cvat=cvat)


def _address_warnings(messages: list[str], path: Path) -> list[str]:
    return [m for m in messages if str(path) in m and "cvat.host" in m]


@pytest.mark.parametrize("selection", ["flag", "environment"])
def test_global_address_wins_over_a_personal_one_with_one_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], selection: str
) -> None:
    path = _personal(
        tmp_path,
        {
            "host": "https://sentinel-host.invalid",
            "organization": "SENTINEL_ORG",
            "username": "SENTINEL_LOGIN",
            "password": "SENTINEL_PASSWORD",
        },
    )
    team = write_team(tmp_path)
    before = path.read_bytes()
    if selection == "environment":
        monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    cfg = CvatConfig.load(path, project_path=team if selection == "flag" else None)
    assert (cfg.host, cfg.organization) == ("https://team-cvat.example", "team")
    assert cfg.username == "SENTINEL_LOGIN"
    assert len(_address_warnings(capture_logs, path)) == 1
    assert not any(s in m for m in capture_logs for s in ("sentinel-host", "SENTINEL_ORG", "SENTINEL_PASSWORD"))
    assert path.read_bytes() == before


def test_the_address_warning_is_printed_once_per_file(tmp_path: Path, capture_logs: list[str]) -> None:
    path = _personal(tmp_path, {"host": "https://sentinel-host.invalid", "username": "a"})
    team = write_team(tmp_path)
    CvatConfig.load(path, project_path=team)
    CvatConfig.load(path, project_path=team)
    assert len(_address_warnings(capture_logs, path)) == 1


@pytest.mark.parametrize(
    "cvat",
    [
        {"host": "", "username": "a"},
        {"organization": "", "username": "a"},
        {"host": "", "organization": None, "username": "a"},
    ],
)
def test_an_empty_personal_address_counts_as_absent(
    tmp_path: Path, capture_logs: list[str], cvat: dict[str, object]
) -> None:
    path = _personal(tmp_path, cvat)
    cfg = CvatConfig.load(path, project_path=write_team(tmp_path))
    assert cfg.host == "https://team-cvat.example"
    assert _address_warnings(capture_logs, path) == []


def test_a_differing_environment_address_stays_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _personal(tmp_path, {"host": "https://sentinel-host.invalid", "username": "a"})
    monkeypatch.setenv("CVAT_HOST", "https://other.example")
    with pytest.raises(ConfigurationError, match="CVAT identity environment overrides conflict"):
        CvatConfig.load(path, project_path=write_team(tmp_path))


def test_a_personal_file_with_an_address_still_loads_standalone(tmp_path: Path, capture_logs: list[str]) -> None:
    path = _personal(tmp_path, {"host": "https://standalone.example", "username": "a"})
    assert CvatConfig.load(path).host == "https://standalone.example"
    assert _address_warnings(capture_logs, path) == []
