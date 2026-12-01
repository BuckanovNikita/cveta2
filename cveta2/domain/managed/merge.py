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
    ImageCandidate,
    ObservedObject,
    ObservedProject,
    ObservedSource,
)
from cveta2.domain.models import CSV_COLUMNS, DeletedImage
from cveta2.domain.partition import completed_task_ids, in_progress_table, partition_annotations_df
from cveta2.domain.verification.cells import is_missing, nonnegative_id, number
from cveta2.domain.verification.schema import BOX_COLUMNS, REQUIRED_COLUMNS

_SIZE_COLUMNS = ("image_width", "image_height")
_NUMERIC_COLUMNS = {*_SIZE_COLUMNS, *BOX_COLUMNS, "rotation", "z_order", "annotation_id", "frame_id", "confidence"}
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
        evidence = ImageCandidate.model_validate(
            {
                "image_name": name,
                "source_index": index,
                "task_id": int(str(task_id)) or None,
                "outcome": outcome,
                "winner": False,
                "digest": annotation_digest(candidate_rows),
            }
        )
        if isinstance(source, ObservedObject) and not task_id:
            candidate_rows = candidate_rows.assign(task_id=None)
        candidates.append(CandidateRows(evidence, candidate_rows))
    return SourceTables(candidates, tables)


def select_winners(
    groups: list[SourceTables], sources: list[ObservedSource]
) -> tuple[pd.DataFrame, list[ImageCandidate]]:
    """Select the highest eligible task, then the earliest source, for each whole image."""
    candidates: dict[str, list[CandidateRows]] = defaultdict(list)
    for group in groups:
        for candidate in group.candidates:
            candidates[candidate.evidence.image_name].append(candidate)
    retained = []
    evidence: list[ImageCandidate] = []
    for name, annotations in candidates.items():
        sizes: dict[tuple[object, object], str] = {}
        for annotation in annotations:
            for width, height in (
                annotation.rows[list(_SIZE_COLUMNS)].drop_duplicates().itertuples(index=False, name=None)
            ):
                if is_missing(width) or is_missing(height):
                    continue
                sizes[(number(width), number(height))] = str(sources[annotation.evidence.source_index].identity[1])
        if len(sizes) > 1:
            raise ManagedDatasetError(f"Conflicting dimensions for {name!r}: {sizes}")
        winner = max(annotations, key=lambda a: a.evidence.precedence)
        if winner.evidence.outcome == "live":
            retained.append(winner.rows)
        evidence.extend(
            candidate.evidence.model_copy(update={"winner": candidate is winner}) for candidate in annotations
        )
    return concatenate(retained), evidence
