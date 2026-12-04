"""Parser-wiring and dispatch smoke tests for the cveta2 CLI."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from cveta2.interfaces.cli import CliApp
from tests.helpers import parse_cli_args, patch_cli_client

if TYPE_CHECKING:
    import argparse
    from pathlib import Path


def _parse(argv: list[str]) -> argparse.Namespace:
    return parse_cli_args(*argv)


_PARSE_CASES: list[tuple[list[str], dict[str, object]]] = [
    (
        ["fetch", "-p", "proj", "-o", "out"],
        {
            "command": "fetch",
            "project": "proj",
            "output_dir": "out",
            "raw": False,
            "completed_only": False,
            "no_skip_validation": False,
            "no_images": False,
            "images_dir": None,
            "save_tasks": False,
            "no_cache": False,
            "force": False,
        },
    ),
    (
        [
            "fetch",
            "--project",
            "1",
            "--output-dir",
            "out",
            "--raw",
            "--completed-only",
            "--no-skip-validation",
            "--no-images",
            "--images-dir",
            "imgs",
            "--save-tasks",
            "--no-cache",
            "--force",
        ],
        {
            "command": "fetch",
            "project": "1",
            "output_dir": "out",
            "raw": True,
            "completed_only": True,
            "no_skip_validation": True,
            "no_images": True,
            "images_dir": "imgs",
            "save_tasks": True,
            "no_cache": True,
            "force": True,
        },
    ),
    (
        ["fetch-task", "-p", "proj", "-t", "42", "43", "-o", "out"],
        {
            "command": "fetch-task",
            "project": "proj",
            "task": ["42", "43"],
            "output_dir": "out",
            "no_cache": False,
            "force": False,
        },
    ),
    (
        ["fetch-task", "-p", "proj", "-t", "-o", "out"],
        {
            "command": "fetch-task",
            "project": "proj",
            "task": [],
            "output_dir": "out",
        },
    ),
    (
        ["convert", "--to-yolo", "-d", "ds.csv", "-o", "out"],
        {
            "command": "convert",
            "to_yolo": True,
            "from_yolo": False,
            "to_coco": False,
            "dataset": "ds.csv",
            "output": "out",
            "link_mode": "auto",
        },
    ),
    (
        [
            "convert",
            "--from-yolo",
            "-i",
            "yolo",
            "-o",
            "out.csv",
            "--names-file",
            "names.yaml",
            "--read-all-sizes",
        ],
        {
            "command": "convert",
            "to_yolo": False,
            "from_yolo": True,
            "to_coco": False,
            "input": "yolo",
            "output": "out.csv",
            "names_file": "names.yaml",
            "read_all_sizes": True,
        },
    ),
    (
        ["convert", "--to-coco", "-d", "ds.csv", "-o", "out"],
        {
            "command": "convert",
            "to_yolo": False,
            "from_yolo": False,
            "to_coco": True,
            "dataset": "ds.csv",
            "output": "out",
        },
    ),
    (
        ["merge", "--old", "a.csv", "--new", "b.csv", "-o", "m.csv", "--by-task"],
        {
            "command": "merge",
            "old": "a.csv",
            "new": "b.csv",
            "output": "m.csv",
            "deleted": None,
            "by_task": True,
        },
    ),
    (
        ["upload", "-p", "proj", "-d", "ds.csv", "--name", "t1", "--complete"],
        {
            "command": "upload",
            "project": "proj",
            "dataset": "ds.csv",
            "name": "t1",
            "complete": True,
            "mark_all_deleted": False,
            "in_progress": None,
            "image_dir": None,
            "labels": None,
        },
    ),
    (
        ["upload", "-p", "proj", "-d", "ds.csv", "--labels", "car", "person", "--segment-size", "1"],
        {
            "command": "upload",
            "project": "proj",
            "dataset": "ds.csv",
            "labels": ["car", "person"],
            "segment_size": 1,
        },
    ),
    (
        ["s3-sync", "-p", "project-a", "--root", "s3://bucket/prefix"],
        {
            "command": "s3-sync",
            "project": "project-a",
            "root": "s3://bucket/prefix",
        },
    ),
    (
        ["s3-sync"],
        {"command": "s3-sync", "project": None, "root": None},
    ),
    (
        ["whats-new", "-p", "proj", "-d", "ds.csv"],
        {"command": "whats-new", "project": "proj", "dataset": "ds.csv"},
    ),
    (
        ["labels", "-p", "proj", "--list"],
        {"command": "labels", "project": "proj", "list_only": True},
    ),
    (
        [
            "task",
            "mark-deleted",
            "-p",
            "proj",
            "-t",
            "42",
            "--frame",
            "1",
            "2",
            "--image",
            "a.jpg",
        ],
        {
            "command": "task",
            "action": "mark-deleted",
            "project": "proj",
            "task": "42",
            "frame": [1, 2],
            "image": ["a.jpg"],
        },
    ),
    (
        ["task", "drop-label", "-p", "proj", "-t", "my-task", "--label", "car"],
        {
            "command": "task",
            "action": "drop-label",
            "task": "my-task",
            "label": "car",
            "yes": False,
        },
    ),
    (
        ["task", "delete", "-p", "proj", "-t", "7", "--yes"],
        {"command": "task", "action": "delete", "task": "7", "yes": True},
    ),
    (
        [
            "task",
            "status",
            "-p",
            "proj",
            "-t",
            "7",
            "--stage",
            "acceptance",
            "--state",
            "in-progress",
        ],
        {
            "command": "task",
            "action": "status",
            "task": "7",
            "stage": "acceptance",
            "state": "in-progress",
        },
    ),
    (
        ["task", "status", "-p", "proj", "-t", "7"],
        {"command": "task", "action": "status", "stage": None, "state": None},
    ),
    (["doctor"], {"command": "doctor", "cache": False}),
    (["doctor", "--cache"], {"command": "doctor", "cache": True}),
    (["setup"], {"command": "setup"}),
    (
        ["verify", "in", "--clearml-project", "P"],
        {"input": "in", "clearml_project": "P", "clean": False, "no_clean": False},
    ),
]


@pytest.mark.parametrize(("argv", "expected"), _PARSE_CASES)
def test_parser_sets_expected_attrs(argv: list[str], expected: dict[str, object]) -> None:
    args = _parse(argv)
    for attr, value in expected.items():
        assert getattr(args, attr) == value


_PARSE_ERROR_CASES: list[list[str]] = [
    ["fetch", "-p", "proj"],
    ["fetch-task", "-p", "proj", "-t", "1"],
    ["convert", "-d", "ds.csv", "-o", "out"],
    ["convert", "--to-yolo", "--from-yolo", "-o", "out"],
    ["merge", "--old", "a.csv", "--new", "b.csv"],
    ["upload", "-p", "proj"],
    ["upload", "-d", "ds.csv", "--segment-size", "0"],
    ["whats-new", "-p", "proj"],
    ["task"],
    ["task", "mark-deleted", "-p", "proj", "--frame", "1"],
    ["task", "drop-label", "-p", "proj", "-t", "1"],
    ["task", "status", "-p", "proj", "-t", "7", "--state", "done"],
    ["setup", "--password", "x"],
    ["verify", "in", "--clean", "--no-clean"],
]


@pytest.mark.parametrize("argv", _PARSE_ERROR_CASES)
def test_parser_rejects_invalid_argv(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        _parse(argv)


@pytest.mark.parametrize("dataset_flag", ["--dataset", "-d"])
def test_upload_parser_preserves_optional_defaults(dataset_flag: str) -> None:
    args = _parse(["upload", dataset_flag, "dataset.csv"])

    assert args.dataset == "dataset.csv"
    assert args.project is None
    assert args.labels is None
    assert args.in_progress is None
    assert args.image_dir is None
    assert args.name is None
    assert args.complete is False
    assert args.mark_all_deleted is False
    assert args.resume is False
    assert args.segment_size is None


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--dataset"],
        ["-d", "dataset.csv", "--labels"],
        ["-d", "dataset.csv", "--labels", "--resume"],
        ["-d", "dataset.csv", "--resume", "false"],
    ],
    ids=[
        "missing-dataset",
        "missing-path",
        "missing-label",
        "label-before-flag",
        "flag-value",
    ],
)
def test_upload_parser_rejects_missing_values_and_boolean_arguments(
    options: list[str],
) -> None:
    with pytest.raises(SystemExit) as caught:
        _parse(["upload", *options])

    assert caught.value.code == 2


def test_upload_dispatch_forwards_selected_values_and_flags() -> None:
    with patch("cveta2.interfaces.cli.run_upload") as handler:
        CliApp().run(
            [
                "upload",
                "--project",
                "team/17",
                "--dataset",
                "dataset.csv",
                "--labels",
                "001",
                "red fox",
                "--in-progress",
                "pending.csv",
                "--image-dir",
                "image files",
                "--name",
                "batch 01",
                "--complete",
                "--mark-all-deleted",
                "--resume",
            ]
        )

    handler.assert_called_once()
    args = handler.call_args.args[0]
    assert args.project == "team/17"
    assert args.dataset == "dataset.csv"
    assert args.labels == ["001", "red fox"]
    assert args.in_progress == "pending.csv"
    assert args.image_dir == "image files"
    assert args.name == "batch 01"
    assert args.complete is True
    assert args.mark_all_deleted is True
    assert args.resume is True


_DISPATCH_CASES: list[tuple[str, list[str]]] = [
    ("run_fetch", ["fetch", "-p", "1", "-o", "out"]),
    ("run_fetch_task", ["fetch-task", "-p", "1", "-t", "1", "-o", "out"]),
    ("run_s3_sync", ["s3-sync"]),
    ("run_upload", ["upload", "-p", "1", "-d", "ds.csv"]),
    ("run_merge", ["merge", "--old", "a.csv", "--new", "b.csv", "-o", "m.csv"]),
    ("run_ignore", ["ignore", "-p", "proj", "--list"]),
    ("run_labels", ["labels", "-p", "proj", "--list"]),
    ("run_convert", ["convert", "--to-yolo", "-d", "ds.csv", "-o", "out"]),
    ("run_whats_new", ["whats-new", "-p", "proj", "-d", "ds.csv"]),
    ("run_doctor", ["doctor"]),
]


@pytest.mark.parametrize(("handler", "argv"), _DISPATCH_CASES)
def test_run_dispatches_to_handler(handler: str, argv: list[str]) -> None:
    with patch(f"cveta2.interfaces.cli.{handler}") as mock_handler:
        CliApp().run(argv)
    mock_handler.assert_called_once()


_MISSING_PATH_CASES: list[tuple[list[str], str]] = [
    (["convert", "--to-yolo", "-o", "out"], "--dataset"),
    (["convert", "--to-coco", "-o", "out"], "--dataset"),
    (["convert", "--from-yolo", "-o", "out.csv"], "--input"),
]


@pytest.mark.parametrize(("argv", "flag"), _MISSING_PATH_CASES)
def test_convert_without_path_exits_cleanly(argv: list[str], flag: str) -> None:
    """A missing -d / -i is a clean Cveta2Error exit, not a pathlib traceback."""
    with pytest.raises(SystemExit) as excinfo:
        CliApp().run(argv)
    assert flag in str(excinfo.value.code)


_TASK_DISPATCH_CASES: list[tuple[str, list[str]]] = [
    (
        "run_task_mark_deleted",
        ["task", "mark-deleted", "-p", "1", "-t", "1", "--image", "a"],
    ),
    (
        "run_task_drop_label",
        ["task", "drop-label", "-p", "1", "-t", "1", "--label", "c"],
    ),
    ("run_task_delete", ["task", "delete", "-p", "1", "-t", "1"]),
    ("run_task_status", ["task", "status", "-p", "1", "-t", "1", "--state", "new"]),
]


@pytest.mark.parametrize(("handler", "argv"), _TASK_DISPATCH_CASES)
def test_task_run_dispatches_to_action(handler: str, argv: list[str]) -> None:
    with patch(f"cveta2.interfaces.cli.{handler}") as mock_handler:
        CliApp().run(argv)
    mock_handler.assert_called_once()


@pytest.mark.parametrize("flag", ["--skip-validation", "--no-skip-validation"])
def test_fetch_task_rejects_both_promotion_flags(flag: str) -> None:
    with pytest.raises(SystemExit):
        _parse(["fetch-task", "-p", "p", "-t", "1", "-o", "out", flag])


def test_fetch_rejects_the_removed_skip_validation_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        _parse(["fetch", "-p", "p", "-o", "out", "--skip-validation"])
    assert caught.value.code == 2
    assert "--skip-validation" in capsys.readouterr().err


@pytest.mark.parametrize("opted_out", [False, True])
@pytest.mark.usefixtures("test_config")
def test_fetch_promotes_by_default_and_echoes_only_the_opt_out(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    opted_out: bool,
) -> None:
    """A resolved rerun command keeps the opt-out alongside service options."""
    with (
        patch_cli_client(),
        patch("cveta2.interfaces.commands.fetch.fetch_project") as service,
        patch(
            "cveta2.interfaces.commands.fetch._resolve_output_dir",
            return_value=tmp_path / "chosen",
        ),
    ):
        CliApp().run(["fetch", "-p", "1", "-o", "out", "--no-images"] + (["--no-skip-validation"] if opted_out else []))
    assert service.call_args.args[2].skip_validation is not opted_out
    out = capsys.readouterr().out
    assert ("--no-skip-validation" in out) is opted_out
    assert " --skip-validation" not in out
