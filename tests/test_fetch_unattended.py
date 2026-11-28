"""``cveta2 fetch`` with an existing output directory, with and without a terminal."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from cveta2.interfaces.cli import main

if TYPE_CHECKING:
    from pathlib import Path

_ASK_SELECT = "cveta2.interfaces.commands.interactive._questionary.ask_select"
_ASK_TEXT = "cveta2.interfaces.commands.interactive._questionary.ask_text"
_OUTPUT_HINT = "Pass a new directory with --output-dir / -o, or set CVETA2_NO_INTERACTIVE=true to overwrite."


def test_fetch_without_terminal_overwrites_an_existing_output_dir(tmp_path: Path) -> None:
    """No terminal acts like CVETA2_NO_INTERACTIVE=true: overwrite, no prompt."""
    output = tmp_path / "output"
    output.mkdir()
    env = {
        name: value
        for name, value in os.environ.items()
        if name != "CVETA2_NO_INTERACTIVE" and not name.startswith("CVAT_")
    }
    env["CVETA2_CONFIG"] = str(tmp_path / "missing-config.yaml")
    result = subprocess.run(  # noqa: S603 - exercise the local module with a test-owned config.
        [sys.executable, "-m", "cveta2", "fetch", "-p", "1", "-o", str(output)],
        stdin=subprocess.DEVNULL,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert "уже существует — перезапись (неинтерактивный режим)" in result.stderr
    assert "--output /" not in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "answers",
    [
        {_ASK_SELECT: EOFError()},
        {_ASK_SELECT: ["change"], _ASK_TEXT: EOFError()},
    ],
    ids=["overwrite-question", "new-path-question"],
)
def test_output_dir_prompt_at_end_of_input_names_the_output_dir_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers: dict[str, object]
) -> None:
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    output = tmp_path / "output"
    output.mkdir()
    unexpected = AssertionError("unexpected text prompt")
    with (
        patch(_ASK_SELECT, side_effect=answers[_ASK_SELECT]),
        patch(_ASK_TEXT, side_effect=answers.get(_ASK_TEXT, unexpected)),
        pytest.raises(SystemExit) as caught,
    ):
        main(["fetch", "-p", "1", "-o", str(output)])
    message = str(caught.value.code)
    assert _OUTPUT_HINT in message
    assert "--output /" not in message
