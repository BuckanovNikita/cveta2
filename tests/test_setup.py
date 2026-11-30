"""The personal setup wizard guards every interaction and leaves failed attempts untouched."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from cveta2.interfaces.cli import main
from cveta2.interfaces.commands.interactive.wizard import SETUP_HINT

if TYPE_CHECKING:
    from pathlib import Path


def test_unattended_setup_exits_while_input_pipe_is_still_open(tmp_path: Path) -> None:
    personal = tmp_path / "personal.yaml"
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd) as reader, os.fdopen(write_fd, "w"):
        result = subprocess.run(
            [sys.executable, "-m", "cveta2", "setup"],
            stdin=reader,
            env={**os.environ, "CVETA2_CONFIG": str(personal)},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    assert result.returncode == 1
    assert result.stdout == ""
    assert SETUP_HINT in result.stderr
    assert not personal.exists()


def test_setup_with_a_closed_stdin_stream_exits_with_the_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    personal = tmp_path / "personal.yaml"
    personal.write_bytes(b"cvat: {username: before}\n")
    closed = io.StringIO()
    closed.close()
    monkeypatch.setattr(sys, "stdin", closed)
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    with pytest.raises(SystemExit) as exited:
        main(["setup"])
    assert SETUP_HINT in str(exited.value.code)
    assert personal.read_bytes() == b"cvat: {username: before}\n"
    assert list(tmp_path.iterdir()) == [personal]
