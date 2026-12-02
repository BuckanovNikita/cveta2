"""Shared and personal CVAT workspace aliases must describe one identity."""

from pathlib import Path

import pytest
import yaml

from cveta2.adapters.config.project import load_global_config
from cveta2.adapters.config.settings import CvatConfig
from cveta2.domain.configuration.models import ConfigurationError, CvatIdentity


def test_blank_shared_organization_resolves_to_the_personal_workspace(tmp_path: Path) -> None:
    """Loading then saving credentials cannot reject an unchanged workspace."""
    shared = tmp_path / "shared.yaml"
    shared.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "cvat": {"host": "https://cvat.example", "organization": ""},
            }
        )
    )
    personal = tmp_path / "personal.yaml"
    personal.write_text(
        yaml.safe_dump(
            {
                "schema_version": 2,
                "global_config": str(shared),
                "cvat": {"username": "alice", "password": "old"},
            }
        )
    )
    original_shared = shared.read_bytes()
    config = CvatConfig.load(personal)
    assert config.organization is None
    assert load_global_config(personal).cvat.organization is None
    with pytest.raises(ConfigurationError, match="cveta2 setup"):
        config.model_copy(update={"password": "new"}).save_to_file(personal)
    assert CvatConfig.load(personal).password == "old"
    assert shared.read_bytes() == original_shared
    assert "organization" not in yaml.safe_load(personal.read_bytes())["cvat"]


def test_blank_organization_is_the_same_neutral_workspace() -> None:
    """Null and empty YAML values both select the personal workspace."""
    assert CvatIdentity(host="https://cvat.example", organization="") == CvatIdentity(host="https://cvat.example")
    assert CvatConfig(organization="").organization is None


def test_empty_environment_organization_does_not_override_shared_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty environment value is unset, while a conflicting name is refused."""
    shared = tmp_path / "shared.yaml"
    shared.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "cvat": {"host": "https://cvat.example", "organization": "team"},
            }
        )
    )
    personal = tmp_path / "personal.yaml"
    personal.write_text(yaml.safe_dump({"schema_version": 2, "cvat": {}, "global_config": str(shared)}))
    monkeypatch.setenv("CVAT_ORGANIZATION", "")
    assert CvatConfig.load(personal).organization == "team"
    monkeypatch.setenv("CVAT_ORGANIZATION", "other")
    assert CvatConfig.load(personal).organization == "team"
