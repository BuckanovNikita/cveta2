"""Whole-image candidate evidence and standalone CVAT partition tables."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import pandas as pd
from pydantic import ValidationError

from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.registry import SavedClasses
from cveta2.domain.managed.snapshot import (
    FetchSnapshot,
    ObservedObject,
    ObservedProject,
    ObservedSource,
)
from cveta2.domain.models import CSV_COLUMNS, DeletedImage
from cveta2.domain.partition import completed_task_ids, in_progress_table, partition_annotations_df
from cveta2.domain.verification.cells import is_missing, nonnegative_id, number
from cveta2.domain.verification.schema import REQUIRED_COLUMNS

DEFERRED_JOB_IDS = "deferred_job_ids"

_SIZE_COLUMNS = ("image_width", "image_height")


def source_archive(index: int) -> str:
    """Locate original rows by position in the source inventory."""
    return f"extended/sources/source_{index}.csv.tar.gz"


def concatenate(frames: Sequence[pd.DataFrame]) -> pd.DataFrame:
    """Combine source-ordered tables, preserving headers on an empty result."""
    if not frames:
        return pd.DataFrame(columns=list(CSV_COLUMNS))
    return pd.concat(frames, ignore_index=True)


@dataclass
class CandidateRows:
    """All eligible annotations for an image from one source and task."""

    image_name: str
    task_id: int
    source_index: int
    outcome: str
    size: tuple[float | None, float | None]
    rows: pd.DataFrame

    @property
    def precedence(self) -> tuple[int, int]:
        """Prefer the highest task ID, then the earliest declared source."""
        return self.task_id, -self.source_index


@dataclass
class SourceTables:
    """Candidate annotations and extended tables from one observed source."""

    candidates: list[CandidateRows]
    extended: dict[str, pd.DataFrame]


@dataclass(frozen=True)
class FetchOptions:
    """What one managed fetch is asked to do: optional extended tables and annotation promotion."""

    raw: bool
    save_tasks: bool
    skip_validation: bool


@dataclass
class ManagedFetch:
    """A complete source generation prepared for local installation."""

    rows: pd.DataFrame
    snapshot: FetchSnapshot
    classes: SavedClasses
    tables: dict[str, pd.DataFrame]


def _task_key(value: object, source: str, position: int) -> int:
    if is_missing(value):
        return 0
    key = nonnegative_id(value)
    if key is None:
        raise ManagedDatasetError(f"{source}, row {position}: invalid task_id")
    return key


def _deletions(raw: pd.DataFrame) -> list[DeletedImage]:
    try:
        return [
            DeletedImage.model_validate({key: value for key, value in record.items() if not is_missing(value)})
            for record in raw.loc[raw["instance_shape"] == "deleted"].to_dict(orient="records")
        ]
    except ValidationError as error:
        raise ManagedDatasetError(f"Invalid CVAT deletion record: {error.error_count()} invalid fields") from error


def _cvat_partitions(
    raw: pd.DataFrame, *, save_tasks: bool, save_raw: bool
) -> tuple[dict[str, pd.DataFrame], set[int], set[tuple[str, int]]]:
    annotations = raw.loc[raw["instance_shape"] != "deleted"]
    deletions = _deletions(raw)
    result = partition_annotations_df(annotations, deletions)
    tables = {
        "extended/obsolete.csv.tar.gz": result.obsolete,
        "extended/in_progress.csv.tar.gz": in_progress_table(result),
        "extended/deleted.csv.tar.gz": pd.DataFrame(
            [record.to_csv_row() for record in result.deleted_images], columns=list(CSV_COLUMNS)
        ),
    }
    if save_raw:
        tables["extended/raw.csv.tar.gz"] = pd.concat(
            [annotations, raw.loc[raw["instance_shape"] == "deleted"]], ignore_index=True
        )
    if save_tasks:
        for task_id, rows in annotations.groupby("task_id", sort=False):
            tables[f"extended/.tasks/task_{task_id}.csv.tar.gz"] = rows
    return (
        tables,
        completed_task_ids(annotations, deletions),
        {(row.image_name, row.task_id) for row in result.reopened_deletions},
    )


def with_task_completion(source: ObservedSource, rows: pd.DataFrame) -> pd.DataFrame:
    """Apply managed eligibility before archiving source rows and calculating partitions."""
    if isinstance(source, ObservedProject):
        eligible = {task.task_id for task in source.tasks if task.eligible}
        return rows.assign(task_completed=rows.task_id.map(nonnegative_id).isin(eligible))
    return rows


def partition_source(
    source: ObservedSource, rows: pd.DataFrame, index: int, *, raw: bool, save_tasks: bool
) -> SourceTables:
    """Apply CVAT eligibility before building per-source candidates for the managed merge."""
    label = str(source.identity[1])
    missing = set(REQUIRED_COLUMNS["cveta2"]) - set(rows.columns)
    if missing:
        raise ManagedDatasetError(f"{label}: missing annotation columns {sorted(missing)}")
    if any(not isinstance(name, str) or not name for name in rows.image_name):
        raise ManagedDatasetError(f"{label}: missing image_name")
    working = (
        rows.drop(columns=DEFERRED_JOB_IDS, errors="ignore") if isinstance(source, ObservedProject) else rows.copy()
    )
    keys = [
        _task_key(value, label, position)
        for position, value in enumerate(working.reindex(columns=["task_id"]).task_id, 2)
    ]
    working["task_id"] = pd.Series(keys, index=working.index, dtype=object)
    tables: dict[str, pd.DataFrame] = {}
    reopened: set[tuple[str, int]] = set()
    if isinstance(source, ObservedProject):
        tables, eligible, reopened = _cvat_partitions(working, save_tasks=save_tasks, save_raw=raw)
        working = working.loc[working.task_id.isin(eligible)]
    candidates = []
    for (name, task_id), group in working.groupby(["image_name", "task_id"], sort=False):
        candidate_rows = group
        deleted = group["instance_shape"].eq("deleted")
        outcome = "live"
        if deleted.any():
            candidate_rows = group.loc[deleted]
            outcome = "reopened" if (name, task_id) in reopened else "deleted"
        dimensions = candidate_rows[list(_SIZE_COLUMNS)].drop_duplicates()
        dimensions = dimensions.dropna()
        sizes = {(number(width), number(height)) for width, height in dimensions.itertuples(index=False, name=None)}
        if len(sizes) > 1:
            raise ManagedDatasetError(f"Conflicting dimensions for {name!r} in {label}: {sizes}")
        width, height = next(iter(sizes), (None, None))
        key = int(str(task_id))
        if isinstance(source, ObservedObject) and not key:
            candidate_rows = candidate_rows.assign(task_id=None)
        candidates.append(CandidateRows(str(name), key, index, outcome, (width, height), candidate_rows))
    return SourceTables(candidates, tables)


def ranked_candidates(groups: list[SourceTables], sources: list[ObservedSource]) -> dict[str, CandidateRows]:
    """Rank whole-image annotations and reject disagreements on image dimensions."""
    by_image: dict[str, list[CandidateRows]] = defaultdict(list)
    for tables in groups:
        for candidate in tables.candidates:
            by_image[candidate.image_name].append(candidate)
    winners = {}
    for name, candidates in by_image.items():
        # A deletion marker can carry zero dimensions when the frame has no pixels to measure.
        sizes = {c.size: sources[c.source_index].identity for c in candidates if all(c.size)}
        if len(sizes) > 1:
            raise ManagedDatasetError(f"Conflicting dimensions for {name!r}: {sizes}")
        winners[name] = max(candidates, key=lambda candidate: candidate.precedence)
    return winners
