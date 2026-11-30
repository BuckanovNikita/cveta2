"""Published-split propagation, source overlap resolution and dataset comparison, without file or network access."""

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from numbers import Integral, Real
from typing import Literal, TypedDict, cast

import pandas as pd
from loguru import logger

from cveta2.domain.managed.models import ManagedError

type SplitName = Literal["train", "val", "test"]
type RowKey = tuple[tuple[str, str], ...]


class RowComparison(TypedDict):
    """Multiset comparison preserves repeated annotation rows."""

    old: int
    new: int
    added: int
    removed: int
    unchanged: int


class ImageComparison(TypedDict):
    """Image identities added, removed or carrying different records."""

    added: list[str]
    removed: list[str]
    changed: list[str]


class ClassComparison(TypedDict):
    """Changes to represented nonempty class labels."""

    added: list[str]
    removed: list[str]


class SplitComparison(TypedDict):
    """Per-split image counts before and after a change."""

    old: dict[str, int]
    new: dict[str, int]


class FrameComparison(TypedDict):
    """JSON-compatible comparison without serializing source row values."""

    rows: RowComparison
    images: ImageComparison
    classes: ClassComparison
    splits: SplitComparison


def _validate_frame(frame: pd.DataFrame, required: Sequence[str] = ()) -> None:
    """Do not let duplicate headers or missing identity pick an arbitrary owner."""
    if not frame.columns.is_unique or any(not isinstance(column, str) or not column for column in frame.columns):
        raise ManagedError("Managed CSV must have unique, nonempty string columns")
    if missing := set(required) - set(frame.columns):
        raise ManagedError(f"Managed CSV lacks required columns: {sorted(missing)}")


def _text(value: object) -> str | None:
    """Lineage and file identifiers are explicit strings, never inferred values."""
    return value if isinstance(value, str) and value and "\x00" not in value else None


def _content_hashes(frame: pd.DataFrame, image_hashes: Mapping[str, str]) -> list[str]:
    """Resolve supplied image hashes without inspecting the filesystem."""
    _validate_frame(frame, ("image_path",))
    digests = []
    for position, path in enumerate(frame["image_path"]):
        if (key := _text(path)) is None:
            raise ManagedError(f"Invalid image_path at row {position}")
        digest = image_hashes.get(key)
        if _text(digest) is None:
            raise ManagedError(f"Missing image content hash at row {position}: {key}")
        digests.append(cast("str", digest))
    return digests


def _published_split(digest: str, split: str) -> SplitName:
    """Accept only a published train, val or test assignment of a content identity."""
    if _text(digest) is None or split not in {"train", "val", "test"}:
        raise ManagedError(f"Invalid published image split assignment: {digest!r}")
    return cast("SplitName", split)


def propagate_splits(
    frame: pd.DataFrame,
    image_hashes: Mapping[str, str],
    published: Mapping[str, str],
) -> tuple[pd.DataFrame, int]:
    """Write each published split over the rows of the same image content.

    Rows of unpublished content keep their own split, even an empty one, and
    rows without a content hash are left unchanged. Returns the copy and the
    number of rows whose split changed.
    """
    _validate_frame(frame, ("image_path",))
    splits = {digest: _published_split(digest, split) for digest, split in published.items()}
    result = frame.copy(deep=True)
    if "split" not in result:
        result["split"] = ""
    values = result["split"].tolist()
    replaced = 0
    for position, path in enumerate(result["image_path"]):
        digest = image_hashes.get(key) if (key := _text(path)) is not None else None
        if digest is not None and (split := splits.get(digest)) is not None and values[position] != split:
            values[position] = split
            replaced += 1
    result["split"] = values
    return result, replaced


def _hashed_rows(frame: pd.DataFrame, image_hashes: Mapping[str, str]) -> list[tuple[str, str, str]]:
    """List (content hash, image name, split) of rows whose path has a hash.

    The name falls back to the path when the frame has no ``image_name`` column.
    """
    _validate_frame(frame, ("image_path",))
    names = frame["image_name"] if "image_name" in frame else frame["image_path"]
    splits = frame["split"] if "split" in frame else [""] * len(frame)
    rows = []
    for path, name, split in zip(frame["image_path"], names, splits, strict=True):
        key = _text(path)
        digest = image_hashes.get(key) if key is not None else None
        label = _text(name)
        if digest is not None and label is not None:
            rows.append((digest, label, split if isinstance(split, str) else ""))
    return rows


def split_collisions(frame: pd.DataFrame, image_hashes: Mapping[str, str]) -> tuple[str, ...]:
    """Name the images of every content that has rows in more than one non-empty split."""
    rows = _hashed_rows(frame, image_hashes)
    splits: dict[str, set[str]] = defaultdict(set)
    for digest, _, split in rows:
        if split:
            splits[digest].add(split)
    return tuple(sorted({name for digest, name, split in rows if split and len(splits[digest]) > 1}))


def split_conflicts(
    frame: pd.DataFrame,
    image_hashes: Mapping[str, str],
    published: Mapping[str, str],
) -> tuple[tuple[str, str, str], ...]:
    """Sorted ``(image_name, published, current)`` for images whose non-empty split differs from the published one."""
    return tuple(
        sorted(
            {
                (name, published[digest], split)
                for digest, name, split in _hashed_rows(frame, image_hashes)
                if split and digest in published and split != published[digest]
            }
        )
    )


def rebuild_assignments(
    frame: pd.DataFrame,
    image_hashes: Mapping[str, str],
    base: Mapping[str, str],
) -> dict[str, SplitName]:
    """Overlay the splits of hashed rows on earlier assignments, keeping removed images."""
    assignments = cast("dict[str, SplitName]", dict(base))
    for row in frame.to_dict(orient="records"):
        split = row.get("split")
        if not isinstance(split, str) or not split:
            continue
        if split not in {"train", "val", "test"}:
            name = _text(row.get("image_name")) or row.get("image_path")
            raise ManagedError(f"Invalid split for image: {name}")
        path = _text(row.get("image_path"))
        if path is not None and (digest := image_hashes.get(path)) is not None:
            assignments[digest] = cast("SplitName", split)
    return dict(sorted(assignments.items()))


def resolve_overlaps(
    frame: pd.DataFrame,
    image_hashes: Mapping[str, str],
    source_order: Sequence[str],
) -> pd.DataFrame:
    """Keep one source's rows for content found in several sources.

    As in ``merge --by-task``, the source with the highest ``task_id`` among
    its rows of that content wins; a source with a task ID beats one without.
    When no source has one, the source listed first in *source_order* wins,
    which also breaks ties. Sources missing from *source_order* rank after the
    listed ones by name. Rows without ``source_id`` are never ranked and stay.
    """
    _validate_frame(frame, ("image_name", "image_path"))
    digests = _content_hashes(frame, image_hashes)
    name_content: dict[str, str] = {}
    grouped: dict[str, list[int]] = defaultdict(list)
    for position, (name, digest) in enumerate(zip(frame["image_name"], digests, strict=True)):
        if (filename := _text(name)) is None:
            raise ManagedError(f"Invalid image filename at row {position}")
        if name_content.setdefault(filename, digest) != digest:
            raise ManagedError(f"Conflicting image filename for different content: {filename}")
        grouped[digest].append(position)
    sources: list[str | None] = (
        [_text(value) for value in frame["source_id"]] if "source_id" in frame else [None] * len(frame)
    )
    task_ids: list[float] = (
        pd.to_numeric(frame["task_id"], errors="coerce").tolist() if "task_id" in frame else [math.nan] * len(frame)
    )
    rank = {name: index for index, name in enumerate(source_order)}
    retained = [True] * len(frame)
    by_task = by_order = 0
    for positions in grouped.values():
        latest: dict[str, float] = {}
        for position in positions:
            if (source := sources[position]) is not None:
                task_id = task_ids[position]
                known = latest.get(source, math.nan)
                latest[source] = task_id if math.isnan(known) or task_id > known else known
        if len(latest) < 2:  # noqa: PLR2004 - an overlap needs two sources.
            continue
        winner, decided_by_task = _overlap_winner(latest, rank)
        by_task += decided_by_task
        by_order += not decided_by_task
        for position in positions:
            retained[position] = sources[position] in {None, winner}
    if by_task or by_order:
        logger.info(
            f"Пересечения источников: {by_task + by_order} изображений; "
            f"по номеру задачи — {by_task}, по порядку источников — {by_order}"
        )
    return frame.iloc[[position for position, keep in enumerate(retained) if keep]].copy(deep=True)


def _overlap_winner(latest: Mapping[str, float], rank: Mapping[str, int]) -> tuple[str, bool]:
    """Pick the source with the highest task ID, else the first listed; report which rule decided."""
    ranked = sorted(latest, key=lambda source: (rank.get(source, len(rank)), source))
    identified = [source for source in ranked if not math.isnan(latest[source])]
    if identified:
        # max keeps the first of equal IDs, so a tie goes to the earlier listed source.
        return max(identified, key=lambda source: latest[source]), True
    return ranked[0], False


def _cell_key(value: object) -> tuple[str, str]:
    """Compare lexical/scalar cells without invoking arbitrary object serializers."""
    if value is None or value is pd.NA or value is pd.NaT:
        return ("missing", "")
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, (bool, Integral)):
        return ("bool", str(value)) if isinstance(value, bool) else ("int", str(int(value)))
    if isinstance(value, Real):
        return ("missing", "") if math.isnan(float(value)) else ("float", str(float(value)))
    if isinstance(value, Decimal):
        return ("missing", "") if value.is_nan() else ("decimal", str(value))
    if isinstance(value, (datetime, date)):
        return (type(value).__name__, value.isoformat())
    raise ManagedError(f"Unsupported comparison cell type: {type(value).__name__}")


def _rows(frame: pd.DataFrame, columns: list[str]) -> list[RowKey]:
    """Canonical column order makes equality independent of CSV header order."""
    return [
        tuple(_cell_key(value) for value in row)
        for row in frame.reindex(columns=columns).itertuples(index=False, name=None)
    ]


def _image_rows(frame: pd.DataFrame, rows: list[RowKey]) -> dict[str, Counter[RowKey]]:
    """Group by explicit output image name, falling back only to output path."""
    column = "image_name" if "image_name" in frame else "image_path"
    grouped: dict[str, Counter[RowKey]] = defaultdict(Counter)
    if column in frame:
        for name, row in zip(frame[column], rows, strict=True):
            if (key := _text(name)) is not None:
                grouped[key][row] += 1
    return dict(grouped)


def _classes(frame: pd.DataFrame) -> set[str]:
    """Count represented class names without introducing a background class."""
    return {name for value in frame.get("instance_label", []) if (name := _text(value)) is not None}


def _split_counts(frame: pd.DataFrame) -> dict[str, int]:
    """Count unique images per split rather than annotation rows."""
    column = "image_name" if "image_name" in frame else "image_path"
    if "split" not in frame or column not in frame:
        return {}
    groups: dict[str, set[str]] = defaultdict(set)
    for raw_split, raw_name in zip(frame["split"], frame[column], strict=True):
        split, name = _text(raw_split), _text(raw_name)
        if split is not None and name is not None:
            groups[split].add(name)
    return {split: len(names) for split, names in sorted(groups.items())}


def compare_frames(old: pd.DataFrame, new: pd.DataFrame) -> FrameComparison:
    """Compare annotation multisets and output image/class/split identities."""
    _validate_frame(old)
    _validate_frame(new)
    columns = sorted(set(old.columns) | set(new.columns))
    old_rows, new_rows = _rows(old, columns), _rows(new, columns)
    before, after = Counter(old_rows), Counter(new_rows)
    old_images, new_images = _image_rows(old, old_rows), _image_rows(new, new_rows)
    return {
        "rows": {
            "old": len(old),
            "new": len(new),
            "added": sum((after - before).values()),
            "removed": sum((before - after).values()),
            "unchanged": sum((before & after).values()),
        },
        "images": {
            "added": sorted(new_images.keys() - old_images.keys()),
            "removed": sorted(old_images.keys() - new_images.keys()),
            "changed": sorted(
                name for name in old_images.keys() & new_images.keys() if old_images[name] != new_images[name]
            ),
        },
        "classes": {
            "added": sorted(_classes(new) - _classes(old)),
            "removed": sorted(_classes(old) - _classes(new)),
        },
        "splits": {"old": _split_counts(old), "new": _split_counts(new)},
    }
