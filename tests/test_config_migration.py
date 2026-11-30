"""Verified updates preserve original bytes, protect credentials and detect intervening edits."""

import stat
from pathlib import Path

import pytest

from cveta2.adapters.config.migration import PersonalSnapshot
from cveta2.domain.configuration.models import ConfigurationError
from tests.legacy_layouts import CURRENT_LAYOUTS, GLOBAL_AS_PERSONAL, OLD_LAYOUTS, TEAM_FILE, write_layout


def test_upgrade_preserves_private_backup_and_skips_identical_rerun(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    before = path.read_bytes()
    document = {
        "schema_version": 2,
        "global_config": str(tmp_path / "team.yaml"),
        "cvat": {"username": "u", "password": "p"},
    }
    snapshot = PersonalSnapshot.read(path)
    backup = snapshot.replace(document)
    assert backup is not None
    assert backup.read_bytes() == before
    assert stat.S_IMODE(backup.stat().st_mode) == stat.S_IMODE(path.stat().st_mode) == 0o600
    assert PersonalSnapshot.read(path).replace(document) is None
    assert list(tmp_path.glob("*.bak")) == [backup]


@pytest.mark.parametrize("name", GLOBAL_AS_PERSONAL)
def test_setup_refuses_team_file_as_personal(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    with pytest.raises(ConfigurationError):
        PersonalSnapshot.read(path)


def test_historical_reference_resolves_beside_personal_file(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.13.0-attached"])
    snapshot = PersonalSnapshot.read(path)
    assert snapshot.reference == tmp_path / TEAM_FILE
    assert snapshot.saved_hosts() == {"https://team-cvat.example"}


def test_refuses_concurrent_change_and_readonly_target(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    snapshot = PersonalSnapshot.read(path)
    path.write_bytes(b"# editor changed it\n")
    with pytest.raises(ConfigurationError):
        snapshot.replace({})
    assert path.read_bytes() == b"# editor changed it\n"
    path.chmod(0o444)
    with pytest.raises(ConfigurationError):
        PersonalSnapshot.read(path).replace({"new": True})
    assert not list(tmp_path.glob("*.bak"))


@pytest.mark.parametrize(
    "content",
    [
        b"cvat: [SECRET",
        b"schema_version: 100",
        b"- item",
        b"schema_version: true",
        b"cvat: {password: SECRET, password: other}",
    ],
)
def test_refuses_invalid_personal_file_without_echo(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "custom"
    path.write_bytes(content)
    with pytest.raises(ConfigurationError) as error:
        PersonalSnapshot.read(path)
    assert "SECRET" not in str(error.value)
    assert path.read_bytes() == content


def test_old_mixed_file_with_duplicate_credentials_and_numeric_cache_key_requires_fresh_login(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.11-int-key-duplicate-cvat"])
    snapshot = PersonalSnapshot.read(path)
    assert snapshot.cvat == {}
    assert snapshot.content == path.read_bytes()
    assert snapshot.reference is None
