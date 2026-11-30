"""First setup verifies the selected team, entered credentials and every shared folder."""

from __future__ import annotations

import os
import stat
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cveta2.adapters.config.project import read_config
from cveta2.adapters.cvat import connection
from cveta2.domain.errors import CvatApiError
from cveta2.interfaces.cli import main
from cveta2.interfaces.commands.interactive import _questionary, primitives
from tests.helpers import write_config_yaml

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def interactive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)


def _answers(monkeypatch: pytest.MonkeyPatch, values: list[str | None], password: str) -> list[str]:
    prompts = []
    answers = iter(values)

    def ask(prompt: str, **_options: object) -> str | None:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(_questionary, "ask_text", ask)
    monkeypatch.setattr(primitives, "prompt_password", lambda _prompt: password)
    return prompts


@pytest.fixture
def workspace(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Emulate authentication and record the workspace of actual SDK project-list requests."""
    reads: list[str | None] = []
    sdk = SimpleNamespace(organization_slug=None)

    def list_projects() -> list[object]:
        reads.append(sdk.organization_slug)
        return []

    def authenticate(*, host: str, credentials: tuple[str, str]) -> nullcontext[SimpleNamespace]:
        if host != "https://team.example" or credentials != ("tester", "entered-secret"):
            raise CvatApiError(f"Authentication rejected: {credentials}", status_code=401)
        return nullcontext(sdk)

    sdk.projects = SimpleNamespace(list=list_projects)
    monkeypatch.setattr(connection, "make_client", authenticate)
    return reads


@pytest.mark.usefixtures("interactive")
@pytest.mark.parametrize("org", ["quality", None])
def test_first_setup_saves_only_verified_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capture_info_logs: list[str],
    workspace: list[str | None],
    org: str | None,
) -> None:
    writable, missing = tmp_path / "cache", tmp_path / "missing"
    writable.mkdir()
    (writable / "existing").write_bytes(b"dataset")
    team = write_config_yaml(
        tmp_path / "team.yaml",
        cvat={"host": "https://team.example", "organization": org},
        cache_folders=[str(missing), str(writable)],
    )
    original = team.read_bytes()
    personal = tmp_path / "custom" / "mine.yaml"
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    monkeypatch.setenv("CVAT_USERNAME", "environment-login")
    monkeypatch.setenv("CVAT_PASSWORD", "environment-secret")
    prompts = _answers(monkeypatch, ["", "tester"], "entered-secret")

    main(["setup"])

    assert str(team) in prompts[0]
    assert workspace == [org or ""]
    assert read_config(personal) == {
        "schema_version": 2,
        "global_config": str(team),
        "cvat": {"username": "tester", "password": "entered-secret"},
    }
    assert stat.S_IMODE(personal.stat().st_mode) == 0o600
    assert team.read_bytes() == original
    assert list(writable.iterdir()) == [writable / "existing"]
    assert (writable / "existing").read_bytes() == b"dataset"
    assert not missing.exists()
    report = "\n".join([*prompts, *capture_info_logs])
    assert "https://team.example" in report
    assert org is None or org in report
    assert report.rfind(str(missing)) < report.rfind(str(writable))
    assert report.count(str(missing)) >= 2
    assert report.count(str(writable)) >= 2
    assert all(secret not in report for secret in ("entered-secret", "environment-login", "environment-secret"))


@pytest.mark.usefixtures("interactive")
@pytest.mark.parametrize("failure", ["missing-team", "invalid-team", "no-folders", "no-access", "rejected", "cancel"])
def test_failed_first_setup_leaves_no_personal_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workspace: list[str | None],
    failure: str,
) -> None:
    personal, team, root = tmp_path / "mine.yaml", tmp_path / "team.yaml", tmp_path / "cache"
    if failure == "invalid-team":
        team.write_text("[malformed")
    elif failure != "missing-team":
        write_config_yaml(
            team, cvat={"host": "https://team.example"}, cache_folders=[] if failure == "no-folders" else [str(root)]
        )
    _answers(
        monkeypatch,
        [None if failure == "cancel" else "", "tester"],
        "refused-password" if failure == "rejected" else "entered-secret",
    )
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    with pytest.raises(SystemExit) as error:
        main(["setup"])
    assert not personal.exists()
    assert not root.exists()
    assert workspace == ([""] if failure == "no-access" else [])
    assert "refused-password" not in str(error.value)


@pytest.mark.usefixtures("interactive", "workspace")
def test_team_changed_during_setup_is_not_attached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    personal, root = tmp_path / "personal.yaml", tmp_path / "cache"
    root.mkdir()
    team = write_config_yaml(tmp_path / "team.yaml", cvat={"host": "https://team.example"}, cache_folders=[str(root)])
    _answers(monkeypatch, ["", "tester"], "entered-secret")

    def change_host(_prompt: str) -> str:
        write_config_yaml(team, cvat={"host": "https://replacement.example"}, cache_folders=[str(root)])
        return "entered-secret"

    monkeypatch.setattr(primitives, "prompt_password", change_host)
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    with pytest.raises(SystemExit):
        main(["setup"])
    assert not personal.exists()


@pytest.mark.usefixtures("interactive", "workspace")
def test_first_setup_never_replaces_a_competing_attachment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    personal, root = tmp_path / "personal.yaml", tmp_path / "cache"
    root.mkdir()
    team = write_config_yaml(tmp_path / "team.yaml", cvat={"host": "https://team.example"}, cache_folders=[str(root)])
    _answers(monkeypatch, ["", "tester"], "entered-secret")

    def concurrent_setup(_prompt: str) -> str:
        personal.write_bytes(b"concurrent configuration")
        return "entered-secret"

    monkeypatch.setattr(primitives, "prompt_password", concurrent_setup)
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    with pytest.raises(SystemExit):
        main(["setup"])
    assert personal.read_bytes() == b"concurrent configuration"


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
@pytest.mark.usefixtures("interactive", "workspace")
def test_setup_reports_read_only_folder_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    personal, readonly, cache = tmp_path / "personal.yaml", tmp_path / "readonly", tmp_path / "cache"
    readonly.mkdir(mode=0o555)
    cache.mkdir()
    team = write_config_yaml(
        tmp_path / "team.yaml", cvat={"host": "https://team.example"}, cache_folders=[str(cache), str(readonly)]
    )
    _answers(monkeypatch, ["", "tester"], "entered-secret")
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    main(["setup"])
    assert any(str(readonly) in line and "Permission denied" in line for line in capture_info_logs)
    assert personal.is_file()
    assert not list(readonly.iterdir())


@pytest.mark.usefixtures("interactive")
def test_setup_refuses_password_input_if_echo_cannot_be_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import getpass
    import warnings

    personal, root = tmp_path / "personal.yaml", tmp_path / "cache"
    root.mkdir()
    team = write_config_yaml(tmp_path / "team.yaml", cvat={"host": "https://team.example"}, cache_folders=[str(root)])
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    answers = iter(["", "tester"])
    monkeypatch.setattr(_questionary, "ask_text", lambda *_args, **_kwargs: next(answers))

    def cannot_hide(_prompt: str) -> str:
        warnings.warn("cannot disable echo", getpass.GetPassWarning, stacklevel=2)
        pytest.fail("getpass is reading a visible password")

    monkeypatch.setattr(getpass, "getpass", cannot_hide)
    with pytest.raises(SystemExit, match="скрыт"):
        main(["setup"])
    assert not personal.exists()


def test_interrupted_private_write_removes_staged_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cveta2.adapters.config.project import create_personal_file

    personal = tmp_path / "personal.yaml"
    document = {
        "schema_version": 2,
        "global_config": str(tmp_path / "team.yaml"),
        "cvat": {"username": "me", "password": "secret"},
    }

    def interrupt(_descriptor: int) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", interrupt)
    with pytest.raises(KeyboardInterrupt):
        create_personal_file(personal, document)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("bad_cvat", [None, [], "invalid"])
def test_malformed_current_credentials_are_rejected(tmp_path: Path, bad_cvat: object) -> None:
    from cveta2.adapters.config.migration import PersonalSnapshot
    from cveta2.domain.errors import Cveta2Error

    personal = write_config_yaml(tmp_path / "personal.yaml", schema_version=2, global_config="team.yaml", cvat=bad_cvat)
    with pytest.raises(Cveta2Error):
        PersonalSnapshot.read(personal)


@pytest.mark.usefixtures("interactive")
def test_verification_uses_network_controls_only_for_the_setup_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.adapters.cvat.transport import _REQUEST_TIMEOUT
    from cveta2.adapters.execution.concurrency import Workers
    from cveta2.adapters.execution.retry import RetryPolicy

    root = tmp_path / "cache"
    root.mkdir()
    personal = tmp_path / "personal.yaml"
    team = write_config_yaml(tmp_path / "team.yaml", cvat={"host": "https://team.example"}, cache_folders=[str(root)])
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    monkeypatch.setenv("CVETA2_DATA_TIMEOUT", "2.75")
    monkeypatch.setenv("CVETA2_RETRY_ATTEMPTS", "9")
    monkeypatch.setenv("CVETA2_CVAT_WORKERS", "3")
    _answers(monkeypatch, ["", "tester"], "entered-secret")
    observed = []
    before = (_REQUEST_TIMEOUT.get(), RetryPolicy.attempts, Workers.cvat)

    def observe(*, host: str, credentials: tuple[str, str]) -> nullcontext[SimpleNamespace]:
        assert host == "https://team.example"
        assert credentials == ("tester", "entered-secret")
        observed.append((_REQUEST_TIMEOUT.get(), RetryPolicy.attempts, Workers.cvat))
        return nullcontext(SimpleNamespace(projects=SimpleNamespace(list=list)))

    monkeypatch.setattr(connection, "make_client", observe)
    main(["setup"])
    assert observed == [(2.75, 9, 3)]
    assert (_REQUEST_TIMEOUT.get(), RetryPolicy.attempts, Workers.cvat) == before
    assert read_config(personal)["cvat"] == {"username": "tester", "password": "entered-secret"}
