"""Exercise first setup against the seeded session's CVAT workspace."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from cveta2.adapters.config.project import read_config
from cveta2.interfaces.cli import main
from cveta2.interfaces.commands.interactive import _questionary, primitives
from tests.helpers import write_config_yaml
from tests.integration.conftest import make_integration_config

if TYPE_CHECKING:
    from pathlib import Path


def test_setup_attaches_after_successful_workspace_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cvat = make_integration_config()
    assert cvat.username
    assert cvat.password
    cache = tmp_path / "cache"
    cache.mkdir()
    team = write_config_yaml(
        tmp_path / "team.yaml", cvat={"host": cvat.host, "organization": cvat.organization}, cache_folders=[str(cache)]
    )
    original = team.read_bytes()
    personal = tmp_path / "personal.yaml"
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["", cvat.username, "", cvat.username])
    passwords = iter([cvat.password + "-invalid", cvat.password])
    monkeypatch.setattr(_questionary, "ask_text", lambda *_args, **_options: next(answers))
    monkeypatch.setattr(primitives, "prompt_password", lambda _prompt: next(passwords))

    with pytest.raises(SystemExit) as error:
        main(["setup"])
    assert error.value.code != 0
    assert not personal.exists()

    main(["setup"])
    assert read_config(personal) == {
        "schema_version": 2,
        "global_config": str(team),
        "cvat": {"username": cvat.username, "password": cvat.password},
    }
    assert team.read_bytes() == original
    assert list(cache.iterdir()) == []
