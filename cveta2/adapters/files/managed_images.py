"""Find the project cache directories containing reviewed external images."""

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from cveta2.adapters.files.dataset import first_image_holder

if TYPE_CHECKING:
    import pandas as pd


def matching_image_roots(rows: "pd.DataFrame", projects: Sequence[Sequence[Path]]) -> list[str]:
    """Collect all mirrors of the retained project-relative paths in configuration order."""
    if "image_path" not in rows:
        return []
    paths = [Path(str(value)) for value in rows["image_path"].dropna().unique() if value]
    matches: dict[str, None] = {}
    for roots in projects:
        relatives = {
            str(path.relative_to(root))
            for root in roots
            for path in paths
            if path.is_relative_to(root) and path != root
        }
        for root in roots:
            if any(first_image_holder((root,), rel, original=rel) for rel in relatives):
                matches[str(root)] = None
    return list(matches)
