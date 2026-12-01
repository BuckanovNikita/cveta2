"""Whole-image candidate evidence and standalone CVAT partition tables."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import pandas as pd
from pydantic import ValidationError

from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.snapshot import (
    FetchSnapshot,
    FrameEvidence,
    ImageCandidate,
    ObservedObject,
    ObservedProject,
    ObservedSource,
)
from cveta2.domain.models import CSV_COLUMNS, DeletedImage
from cveta2.domain.partition import completed_task_ids, in_progress_table, partition_annotations_df
from cveta2.domain.verification.cells import explicitly_true, is_missing, nonnegative_id, number
from cveta2.domain.verification.schema import BOX_COLUMNS, REQUIRED_COLUMNS

_SIZE_COLUMNS = ("image_width", "image_height")
_NUMERIC_COLUMNS = {
    *_SIZE_COLUMNS,
    *BOX_COLUMNS,
    "rotation",
    "z_order",
    "annotation_id",
    "task_id",
    "frame_id",
    "confidence",
}
_NON_ANNOTATION = {"image_path", "split", "task_updated_date", "task_name", "job_stage", "job_state", "task_completed"}


def concatenate(frames: Sequence[pd.DataFrame]) -> pd.DataFrame:
    """Combine source-ordered tables, preserving headers on an empty result."""
    if not frames:
        return pd.DataFrame(columns=list(CSV_COLUMNS))
    return pd.concat(frames, ignore_index=True)


def _canonical_cell(column: str, value: object) -> object:
    if is_missing(value):
        return None
    if column in _NUMERIC_COLUMNS:
        parsed = number(value)
        if parsed is not None:
            return parsed
    if column == "attributes" and isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return str(value)


def annotation_digest(frame: pd.DataFrame) -> str:
    """Hash normalized source rows as a multiset independent of paths, split or row order."""
    columns = sorted(set(frame.columns) - _NON_ANNOTATION)
    normalized = []
    for row in frame[columns].itertuples(index=False, name=None):
        cells = {
            key: _canonical_cell(key, value) for key, value in zip(columns, row, strict=True) if not is_missing(value)
        }
        normalized.append(json.dumps(cells, sort_keys=True, ensure_ascii=False))
    return hashlib.sha256(json.dumps(sorted(normalized), ensure_ascii=False).encode()).hexdigest()


@dataclass
class CandidateRows:
    """An eligible source annotation and the evidence persisted for it."""

    evidence: ImageCandidate
    rows: pd.DataFrame


@dataclass
class SourceTables:
    """Candidate annotations and extended tables from one observed source."""

    candidates: list[CandidateRows]
    extended: dict[str, pd.DataFrame]


@dataclass(frozen=True)
class FetchOptions:
    """Optional extended tables to preserve for this generation."""

    raw: bool
    save_tasks: bool


@dataclass
class ManagedFetch:
    """A complete source generation prepared for local installation."""

    rows: pd.DataFrame
    snapshot: FetchSnapshot
    tables: dict[str, pd.DataFrame]


def _task_key(value: object, source: str, position: int) -> int:
    if is_missing(value):
        return 0
    key = nonnegative_id(value)
    if key is None:
        raise ManagedDatasetError(f"{source}, row {position}: invalid task_id {value!r}")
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
    working = rows.copy()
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
        evidence = ImageCandidate.model_validate(
            {
                "image_name": name,
                "source_index": index,
                "task_id": int(str(task_id)) or None,
                "outcome": outcome,
                "winner": False,
                "image_width": int(width) if width is not None else None,
                "image_height": int(height) if height is not None else None,
                "digest": annotation_digest(candidate_rows),
            }
        )
        if isinstance(source, ObservedObject) and not task_id:
            candidate_rows = candidate_rows.assign(task_id=None)
        candidates.append(CandidateRows(evidence, candidate_rows))
    return SourceTables(candidates, tables)


def ranked_candidates(
    groups: list[SourceTables], sources: list[ObservedSource]
) -> tuple[dict[str, CandidateRows], list[ImageCandidate]]:
    """Rank whole-image annotations and reject disagreements on image dimensions."""
    by_image: dict[str, list[CandidateRows]] = defaultdict(list)
    for tables in groups:
        for candidate in tables.candidates:
            by_image[candidate.evidence.image_name].append(candidate)
    winners = {}
    evidence: list[ImageCandidate] = []
    for name, candidates in by_image.items():
        # A deletion marker can carry zero dimensions when the frame has no pixels to measure.
        sizes = {
            (c.evidence.image_width, c.evidence.image_height): sources[c.evidence.source_index].identity
            for c in candidates
            if c.evidence.image_width and c.evidence.image_height
        }
        if len(sizes) > 1:
            raise ManagedDatasetError(f"Conflicting dimensions for {name!r}: {sizes}")
        winner = max(candidates, key=lambda candidate: candidate.evidence.precedence)
        winners[name] = winner
        evidence.extend(
            candidate.evidence.model_copy(update={"winner": candidate is winner}) for candidate in candidates
        )
    return winners, evidence


def source_row_digest(rows: pd.DataFrame) -> str:
    """Identify exact CSV cells, including original splits, timestamps and local paths."""
    values = [
        [None if is_missing(value) else str(value) for value in row]
        for row in rows.reindex(columns=list(CSV_COLUMNS)).itertuples(index=False, name=None)
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def frame_evidence(rows: pd.DataFrame) -> list[FrameEvidence]:
    """Record each task/image contribution independently of edited publication rows."""
    records = []
    grouped = rows.groupby(["image_name", rows["instance_shape"].eq("deleted")], sort=False)
    for (name, deleted), group in grouped:
        first = group.iloc[0]
        completed = first.get("task_completed")
        records.append(
            FrameEvidence(
                image_name=str(name),
                deleted=bool(deleted),
                completed=(first.get("job_stage") == "acceptance" and first.get("job_state") == "completed")
                if is_missing(completed)
                else explicitly_true(completed),
                width=int(number(first.get("image_width")) or 0),
                height=int(number(first.get("image_height")) or 0),
                digest=annotation_digest(group),
                source_digest=source_row_digest(group),
            )
        )
    return records
