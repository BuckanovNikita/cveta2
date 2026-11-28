"""The CLI boundary turns failures of any command into a clean exit message."""

import os
import subprocess
import sys
from pathlib import Path

from tests.helpers import csv_row, write_dataset_csv


def test_a_filesystem_error_exits_with_a_message_instead_of_a_traceback(tmp_path: Path) -> None:
    old = write_dataset_csv(tmp_path / "a.csv", [csv_row("a.jpg")])
    new = write_dataset_csv(tmp_path / "b.csv", [csv_row("b.jpg")])
    output = tmp_path / "merged"
    output.mkdir()
    env = {**os.environ, "CVETA2_CONFIG": str(tmp_path / "config.yaml")}

    result = subprocess.run(  # noqa: S603 - exercise the local module with test-owned files.
        [sys.executable, "-m", "cveta2", "merge", "--old", str(old), "--new", str(new), "-o", str(output)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=env,
    )

    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert "Ошибка ввода-вывода: IsADirectoryError: " in result.stderr
    assert str(output) in result.stderr
    assert list(output.iterdir()) == []
