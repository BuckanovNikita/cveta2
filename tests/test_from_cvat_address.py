"""The CVAT address of a global file created from CVAT: four sources, one pair, checked before login."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from cveta2.domain.configuration.models import CvatIdentity
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.commands.setup_from_cvat import (
    AddressSources,
    read_address_sources,
    resolve_from_cvat_address,
)
from tests.helpers import make_args, write_config_yaml

_HOST = "https://cvat.example.com"
_ORG = "my-team"
_OTHER = "https://old.example.com"
_TARGET = CvatIdentity(host=_HOST, organization=_ORG)
_BASE = AddressSources(
    target_path=Path("/team/global-config.yaml"), personal_path=Path("/home/alice/.config/cveta2/config.yaml")
)


def _resolve(**changes: Any) -> tuple[str, str | None]:
    identity = resolve_from_cvat_address(replace(_BASE, **changes))
    return identity.host, identity.organization


def _refusal(**changes: Any) -> str:
    with pytest.raises(Cveta2Error) as caught:
        resolve_from_cvat_address(replace(_BASE, **changes))
    return str(caught.value)


def test_address_comes_from_the_existing_target() -> None:
    assert _resolve(target=_TARGET, personal_host=_OTHER) == (_HOST, _ORG)


def test_flags_must_match_the_existing_target() -> None:
    message = _refusal(target=_TARGET, host=_OTHER)
    assert "--host" in message
    assert str(_BASE.target_path) in message
    assert "--organization" in _refusal(target=_TARGET, organization="other")
    assert _resolve(target=_TARGET, host=_HOST + "/", organization=_ORG) == (_HOST, _ORG)
    assert _resolve(target=_TARGET, organization=_ORG) == (_HOST, _ORG)
    assert _resolve(target=CvatIdentity(host=_HOST), host=_HOST, organization="") == (_HOST, None)


def test_flags_form_the_address_of_a_new_target() -> None:
    assert _resolve(host=_HOST, organization=_ORG, personal_host=_OTHER) == (_HOST, _ORG)


def test_host_without_organization_is_the_personal_workspace() -> None:
    assert _resolve(host=_HOST, personal_organization=_ORG) == (_HOST, None)


def test_organization_without_host_on_a_new_target_is_refused() -> None:
    assert "--host URL --organization SLUG" in _refusal(organization=_ORG, personal_host=_HOST)


def test_environment_comes_before_the_personal_file() -> None:
    assert _resolve(env_host=_HOST, env_organization=_ORG, personal_host=_OTHER) == (_HOST, _ORG)


def test_environment_organization_alone_is_not_a_source() -> None:
    assert _resolve(env_organization=_ORG, personal_host=_HOST, personal_organization=_ORG) == (_HOST, _ORG)
    message = _refusal(env_organization=_ORG, personal_host=_HOST, personal_organization="other")
    assert "CVAT_ORGANIZATION" in message


def test_personal_address_is_the_last_source() -> None:
    assert _resolve(personal_host=_HOST) == (_HOST, None)


def test_no_source_asks_for_host() -> None:
    assert "--host URL" in _refusal()


@pytest.mark.parametrize(
    ("changes", "name"),
    [
        ({"host": _HOST, "env_host": _OTHER}, "CVAT_HOST"),
        ({"target": _TARGET, "env_host": _OTHER}, "CVAT_HOST"),
        ({"host": _HOST, "organization": _ORG, "env_organization": "other"}, "CVAT_ORGANIZATION"),
    ],
)
def test_environment_that_differs_is_refused(changes: dict[str, Any], name: str) -> None:
    assert name in _refusal(**changes)


def test_environment_that_agrees_is_accepted() -> None:
    assert _resolve(host=_HOST, organization=_ORG, env_host=_HOST, env_organization=_ORG) == (_HOST, _ORG)


@pytest.mark.parametrize(
    ("changes", "source"),
    [
        ({"host": "ftp://bob:secret@h"}, "--host"),
        ({"env_host": "ftp://bob:secret@h"}, "CVAT_HOST"),
        ({"personal_host": "ftp://bob:secret@h"}, "cvat.host"),
    ],
)
def test_invalid_host_is_refused_without_its_value(changes: dict[str, Any], source: str) -> None:
    message = _refusal(**changes)
    assert source in message
    for fragment in ("secret", "bob", "ftp"):
        assert fragment not in message


def test_read_address_sources_normalizes_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVAT_HOST", _HOST + "/")
    monkeypatch.setenv("CVAT_ORGANIZATION", "")
    args = make_args(host=None, organization=None)
    sources = read_address_sources(args, tmp_path / "config.yaml", tmp_path / "team.yaml", None)
    assert sources.env_host == _HOST
    assert sources.env_organization is None


def test_read_address_sources_reads_the_flags_and_the_personal_address(tmp_path: Path) -> None:
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat={"host": _HOST + "/", "organization": "", "username": "a"})
    sources = read_address_sources(make_args(host=_OTHER, organization="x"), cfg, tmp_path / "team.yaml", _TARGET)
    assert (sources.personal_host, sources.personal_organization) == (_HOST, None)
    assert (sources.host, sources.organization, sources.target) == (_OTHER, "x", _TARGET)
    assert sources.personal_path == cfg


def test_personal_address_that_is_not_a_string_counts_as_absent(tmp_path: Path) -> None:
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat={"host": 8080, "organization": ["x"], "username": "a"})
    sources = read_address_sources(make_args(host=None, organization=None), cfg, tmp_path / "team.yaml", None)
    assert (sources.personal_host, sources.personal_organization) == (None, None)


def test_bundled_default_address_is_not_a_source(tmp_path: Path) -> None:
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat={"username": "alice", "password": "private"})
    sources = read_address_sources(make_args(host=None, organization=None), cfg, tmp_path / "team.yaml", None)
    assert sources.personal_host is None
    with pytest.raises(Cveta2Error) as caught:
        resolve_from_cvat_address(sources)
    assert "--host URL" in str(caught.value)
    assert "localhost" not in str(caught.value)


@pytest.mark.parametrize("reference", ["other.yaml", "gone.yaml"])
def test_address_sources_never_read_the_attached_global_file(tmp_path: Path, reference: str) -> None:
    other = {"host": _OTHER, "organization": "x"}
    write_config_yaml(tmp_path / "other.yaml", schema_version=1, cvat=other, projects={})
    cfg = write_config_yaml(
        tmp_path / "config.yaml", schema_version=1, global_config=str(tmp_path / reference), cvat={"username": "a"}
    )
    sources = read_address_sources(make_args(host=None, organization=None), cfg, tmp_path / "team.yaml", None)
    assert (sources.personal_host, sources.personal_organization) == (None, None)
    with pytest.raises(Cveta2Error, match="--host URL"):
        resolve_from_cvat_address(sources)
