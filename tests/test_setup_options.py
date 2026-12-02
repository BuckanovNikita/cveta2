"""The single personal setup command rejects arguments before inspecting historical personal data."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from cveta2.interfaces.cli import main

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "flag",
    [
        "--config",
        "--global-config",
        "--migrate-config",
        "--global",
        "--from-cvat",
        "--project",
        "-p",
        "--list",
        "--unset",
        "--reset",
        "--username",
        "--password",
        "--images-root",
        "--tasks-root",
        "--images-dir",
        "--host",
        "--organization",
        "--local-overrides",
        "--sync-root",
        "--ignored-prefix",
        "--task-cache-s3",
        "--clearml-project",
        "--dataset-name",
        "--output-uri",
        "--api-url",
        "--empty-class",
        "--s3-root",
        "--cache-folder",
    ],
)
def test_retired_setup_arguments_are_usage_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    personal = tmp_path / "original.yaml"
    original = b"cvat: {username: alice, password: hidden}\nsync_roots: {draft: old-path}\n"
    personal.write_bytes(original)
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    with pytest.raises(SystemExit) as exited:
        main(["setup", flag])
    assert exited.value.code == 2
    error = capsys.readouterr().err
    assert "unrecognized arguments" in error
    assert flag in error
    assert personal.read_bytes() == original
    assert list(tmp_path.iterdir()) == [personal]


def test_setup_help_names_selectors_without_reading_personal_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    personal = tmp_path / "legacy.yaml"
    personal.write_bytes(b"broken: [")
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    with pytest.raises(SystemExit) as exited:
        main(["setup", "--help"])
    assert exited.value.code == 0
    help_text = capsys.readouterr().out
    assert "CVETA2_GLOBAL_CONFIG" in help_text
    assert "CVETA2_CONFIG" in help_text
    assert personal.read_bytes() == b"broken: ["
