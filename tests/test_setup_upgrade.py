"""Replay released personal layouts through the same wizard a user invokes after upgrading."""

import sys
from pathlib import Path

import pytest

from cveta2.adapters.config.project import read_config
from cveta2.adapters.config.settings import CvatConfig
from cveta2.domain.configuration.models import ProjectConfig
from cveta2.interfaces.cli import main
from cveta2.interfaces.commands import setup_attachment
from cveta2.interfaces.commands.interactive import _questionary, primitives
from tests.legacy_layouts import CURRENT_LAYOUTS, OLD_LAYOUTS, TEAM_FILE, Layout, write_layout

# Patch releases share the file format of their minor release.
_RELEASES = [
    "0.1.0",
    "0.1.1",
    "0.2.0",
    "0.2.1",
    "0.3.0",
    "0.4.0",
    "0.5.0",
    "0.5.1",
    "0.5.2",
    "0.5.3",
    "0.5.4",
    "0.6.0",
    "0.7.0",
    "0.8.0",
    "0.9.0",
    "0.9.1",
    "0.10.0",
    "0.11.0",
    "0.11.1",
    "0.12.0",
    "0.12.1",
    "0.13.0",
    "0.13.1",
    "0.13.2",
    "0.13.3",
    "0.14.0",
    "0.14.1",
    "0.15.0",
    "0.15.1",
    "0.16.0",
    "0.16.1",
    "0.16.2",
    "0.17.0",
    "0.18.0",
    "0.19.0",
    "0.20.0",
    "0.21.0",
    "0.22.0",
    "0.23.0",
    "0.24.0",
]


def _layout(minor: int) -> Layout:
    if minor == 1:
        return OLD_LAYOUTS["v0.1.0"]
    if minor <= 10:
        return OLD_LAYOUTS["v0.2.0"]
    if minor <= 12:
        return OLD_LAYOUTS["v0.11.0"]
    if minor <= 15:
        return OLD_LAYOUTS["v0.13.0-attached"]
    return CURRENT_LAYOUTS["v0.17-attached"]


def _team(tmp_path: Path, host: str) -> Path:
    team = tmp_path / TEAM_FILE
    team.write_text(f"cvat: {{host: {host}, organization: new-team}}\ncache_folders: [{tmp_path}]\n")
    return team


@pytest.fixture(autouse=True)
def _terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)


def _prompts(monkeypatch: pytest.MonkeyPatch, texts: list[str], confirmations: list[bool]) -> None:
    replies = iter(texts)
    choices = iter(confirmations)
    monkeypatch.setattr(_questionary, "ask_text", lambda *_a, **_kw: next(replies))
    monkeypatch.setattr(_questionary, "ask_confirm", lambda *_a, **_kw: next(choices))
    monkeypatch.setattr(primitives, "prompt_password", lambda _prompt: "fresh-password")


@pytest.mark.parametrize("release", _RELEASES)
def test_direct_upgrade_and_repeat(tmp_path: Path, release: str, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_layout(tmp_path, _layout(int(release.split(".")[1])))
    team = _team(tmp_path, "https://sentinel-host.invalid")
    original = path.read_bytes()
    calls = []
    monkeypatch.setattr(setup_attachment, "verify_attachment", lambda cfg, login: calls.append((cfg.cvat, login)))
    _prompts(monkeypatch, [str(team), ""], [True, True, True, True])
    main(["setup"])
    main(["setup"])
    result = read_config(path)
    assert set(result) == {"schema_version", "global_config", "cvat"}
    assert result["cvat"] == {"username": "SENTINEL_LOGIN", "password": "SENTINEL_PASSWORD"}
    assert len(calls) == 2
    assert all(identity.organization == login.organization == "new-team" for identity, login in calls)
    (backup,) = tmp_path.glob("*.bak")
    assert backup.read_bytes() == original


def test_changed_server_receives_only_new_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    team = _team(tmp_path, "https://different.example")
    _prompts(monkeypatch, [str(team), "new-user"], [True])
    calls = []
    monkeypatch.setattr(setup_attachment, "verify_attachment", lambda _team, candidate: calls.append(candidate))
    main(["setup"])
    assert [(c.host, c.username, c.password) for c in calls] == [
        ("https://different.example", "new-user", "fresh-password")
    ]
    assert read_config(path)["cvat"] == {"username": "new-user", "password": "fresh-password"}


@pytest.mark.parametrize("outcome", ["cancel", "concurrent", "refused"])
def test_no_replace_after_failed_review_or_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    path = tmp_path / "config.yaml"
    path.write_bytes(b"cvat: {username: old-user, password: old-password}\n")
    original = path.read_bytes()
    team = _team(tmp_path, "https://different.example")
    _prompts(monkeypatch, [str(team), "new-user"], [False, outcome != "cancel"])
    calls = []

    def verify(_team: ProjectConfig, candidate: CvatConfig) -> None:
        calls.append(candidate.password)
        if outcome == "refused":
            raise PermissionError
        path.write_bytes(b"# concurrent edit")

    monkeypatch.setattr(setup_attachment, "verify_attachment", verify)
    with pytest.raises(SystemExit):
        main(["setup"])
    assert calls == ([] if outcome == "cancel" else ["fresh-password"])
    assert path.read_bytes() == (b"# concurrent edit" if outcome == "concurrent" else original)
    assert not list(tmp_path.glob("*.bak"))


@pytest.mark.parametrize("target", ["https://historical.example", "https://stale.example"])
def test_conflicting_saved_hosts_require_fresh_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    personal = tmp_path / "config.yaml"
    old_team = tmp_path / "old-team.yaml"
    old_team.write_text("cvat: {host: https://historical.example}\n")
    personal.write_text(
        "global_config: old-team.yaml\ncvat: {host: https://stale.example, username: old-user, password: old-secret}\n"
    )
    team = _team(tmp_path, target)
    _prompts(monkeypatch, [str(team), "fresh-user"], [True])
    candidates = []
    monkeypatch.setattr(setup_attachment, "verify_attachment", lambda _team, candidate: candidates.append(candidate))
    main(["setup"])
    assert [(c.host, c.username, c.password) for c in candidates] == [(target, "fresh-user", "fresh-password")]


def test_interrupting_the_reuse_question_stops_setup_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal = tmp_path / "config.yaml"
    personal.write_text("cvat: {username: saved-user, password: saved-secret}\n")
    original = personal.read_bytes()
    team = _team(tmp_path, "https://team.example")
    _prompts(monkeypatch, [str(team)], [])
    monkeypatch.setattr(_questionary, "ask_confirm", lambda *_args, **_kwargs: None)
    with pytest.raises(SystemExit):
        main(["setup"])
    assert personal.read_bytes() == original
    assert not list(tmp_path.glob("*.bak"))
