"""Cache mirrors recorded for managed dataset versions."""

from pathlib import Path

import pandas as pd

from cveta2.adapters.files.managed_images import matching_image_roots


def test_collect_all_matching_mirrors_for_retained_nested_paths(tmp_path: Path) -> None:
    mirrors = [tmp_path / name for name in ("first", "second", "unrelated")]
    for root in mirrors[:2]:
        (root / "nested").mkdir(parents=True)
        (root / "nested/steel.png").touch()
    mirrors[2].mkdir()
    (mirrors[2] / "steel.png").touch()
    (mirrors[2] / "removed.png").touch()
    rows = pd.DataFrame({"image_path": [str(mirrors[0] / "nested/steel.png"), str(mirrors[2] / "removed.png")]})

    assert matching_image_roots(rows, [mirrors]) == [str(root) for root in mirrors]
    assert matching_image_roots(rows.iloc[:1], [mirrors, mirrors]) == [str(root) for root in mirrors[:2]]
    assert matching_image_roots(rows.iloc[:0], [mirrors]) == []
