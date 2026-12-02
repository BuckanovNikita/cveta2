"""Ordinary configuration readers never consume or rewrite a historical personal file."""

from pathlib import Path

import pytest

from cveta2 import CvatConfig
from cveta2.domain.configuration.models import ConfigurationError, MigrationRequired
from tests.legacy_layouts import CURRENT_LAYOUTS, OLD_LAYOUTS, write_layout


@pytest.mark.parametrize(
    "name",
    [
        "v0.1.0",
        "v0.2.0",
        "v0.11.0",
        "v0.13.0-attached",
        "unversioned-project-config",
        "standalone-connection-only",
        "v0.15.1-empty-host",
        "v0.16-attached",
        "v0.17-attached",
        "v0.17-unknown-key",
    ],
)
def test_released_layout_needs_verified_setup(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, (OLD_LAYOUTS | CURRENT_LAYOUTS)[name])
    before = path.read_bytes()
    with pytest.raises(MigrationRequired, match="cveta2 setup"):
        CvatConfig.load(path)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.bak"))


@pytest.mark.parametrize(
    "name", ["versioned-duplicate-key", "unversioned-duplicate-cvat", "schema-2-project-config", "global-as-personal"]
)
def test_invalid_layout_cannot_supply_credentials(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    with pytest.raises(ConfigurationError):
        CvatConfig.from_file(path)
