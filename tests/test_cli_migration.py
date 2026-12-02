"""Only bare setup may upgrade a historical file."""

from pathlib import Path

import pytest

from cveta2.interfaces.cli import CliApp
from tests.helpers import csv_row, write_dataset_csv
from tests.legacy_layouts import OLD_LAYOUTS, write_layout


def test_fetch_requires_setup_without_touching_legacy_file(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    with pytest.raises(SystemExit, match="cveta2 setup"):
        CliApp().run(["fetch", "-p", "7", "-o", str(tmp_path / "out")])
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.bak"))


def test_independent_merge_leaves_personal_file_untouched(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    old = write_dataset_csv(tmp_path / "old.csv", [csv_row("a.jpg")])
    new = write_dataset_csv(tmp_path / "new.csv", [csv_row("b.jpg")])
    before = path.read_bytes()
    out = tmp_path / "merged.csv"
    CliApp().run(["merge", "--old", str(old), "--new", str(new), "-o", str(out)])
    assert out.is_file()
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.bak"))
