"""Verification of managed annotations against recorded local evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from cveta2.domain.managed.snapshot import ObservedProject
from cveta2.domain.verification.cells import is_missing, nonnegative_id, number
from cveta2.domain.verification.models import Issue
from cveta2.domain.verification.validation import validate_dataframe

if TYPE_CHECKING:
    import pandas as pd

    from cveta2.domain.managed.metadata import ManagedDefinition
    from cveta2.domain.managed.snapshot import FetchSnapshot


@dataclass(frozen=True)
class ManagedVerificationResult:
    """Local verification findings and counts for a managed dataset directory."""

    blockers: tuple[str, ...] = ()
    findings: tuple[Issue, ...] = ()
    row_count: int = 0
    archive_count: int = 0
    image_names: dict[int, str] = field(default_factory=dict, repr=False, compare=False)

    @property
    def ready(self) -> bool:
        """Whether the version is internally consistent and complete."""
        return not self.blockers


def _class_findings(frame: pd.DataFrame, definition: ManagedDefinition) -> list[Issue]:
    if definition.classes is None or not {"instance_shape", "instance_label"}.issubset(frame.columns):
        return []

    by_name = {entry.name: entry for entry in definition.classes.values()}
    seen: set[str] = set()
    issues: list[Issue] = []
    for position, (shape, label) in enumerate(zip(frame["instance_shape"], frame["instance_label"], strict=True)):
        if shape != "box" or is_missing(label):
            continue
        seen.add(label)
        if label not in by_name:
            issues.append(
                Issue(
                    code="unknown_class",
                    message="The box label is missing from the frozen class map.",
                    row_position=position,
                    columns=("instance_label",),
                )
            )
    for registry_number, entry in definition.classes.items():
        expected_empty = entry.name not in seen
        if entry.is_empty != expected_empty:
            issues.append(
                Issue(
                    code="class_presence_mismatch",
                    message=f"dataset.yaml classes.{registry_number}.is_empty disagrees with dataset.csv.",
                )
            )
    return issues


def _task_matches(value: object, recorded_id: int | None) -> bool:
    if is_missing(value):
        return recorded_id is None
    if number(value) is None:
        return False
    # Compare exactly, including integral decimal notation emitted by pandas.
    task = Decimal(str(value))
    return task == (recorded_id if recorded_id is not None else 0)


def _inventory_findings(frame: pd.DataFrame, snapshot: FetchSnapshot) -> list[Issue]:
    """Check task membership when all annotation sources are CVAT projects."""
    projects = [s for s in snapshot.sources if isinstance(s, ObservedProject)]
    if len(projects) != len(snapshot.sources):
        # A CSV source may supply arbitrary task IDs, including an empty cell.
        return []
    eligible = {task.task_id for project in projects for task in project.tasks if task.eligible}
    return [
        Issue(
            code="unknown_source_task",
            message="The row requires an eligible CVAT task ID from tasks.yaml.",
            row_position=position,
            columns=("task_id",),
        )
        for position, value in enumerate(frame.reindex(columns=["task_id"]).task_id)
        if nonnegative_id(value) not in eligible
    ]


def legacy_winner_findings(frame: pd.DataFrame, snapshot: FetchSnapshot) -> list[Issue]:
    """Verify the per-image ownership supplied with schema v1."""
    if "image_name" not in frame:
        return []

    winners = {candidate.image_name: candidate for candidate in snapshot.candidates if candidate.winner}
    issues: list[Issue] = []
    for position, (name, task) in enumerate(frame.reindex(columns=["image_name", "task_id"]).itertuples(index=False)):
        winner = winners.get(name)
        if winner is None or winner.outcome != "live":
            issues.append(
                Issue(
                    code="missing_live_winner",
                    message="The image has no live winner in tasks.yaml.",
                    row_position=position,
                    columns=("image_name",),
                )
            )
        elif not _task_matches(task, winner.task_id):
            issues.append(
                Issue(
                    code="winner_task_mismatch",
                    message="The task ID disagrees with the recorded winner in tasks.yaml.",
                    row_position=position,
                    columns=("task_id",),
                )
            )
    return issues


def _published_row_findings(frame: pd.DataFrame) -> list[Issue]:
    issues: list[Issue] = []
    if "split" not in frame:
        issues.append(Issue(code="missing_split", message="dataset.csv requires a split column.", columns=("split",)))
    else:
        issues.extend(
            Issue(
                code="pending_split",
                message="Assign a train, val or test split before publication.",
                row_position=position,
                columns=("split",),
            )
            for position, split in enumerate(frame["split"])
            if is_missing(split)
        )
    if "instance_shape" in frame:
        issues.extend(
            Issue(
                code="deleted_image",
                message="A published row must describe a box or a negative image.",
                row_position=position,
                columns=("instance_shape",),
            )
            for position, shape in enumerate(frame["instance_shape"])
            if shape == "deleted"
        )
    return issues


def verify_annotations(
    frame: pd.DataFrame, definition: ManagedDefinition, snapshot: FetchSnapshot
) -> tuple[Issue, ...]:
    """Validate complete annotation rows using only the captured payload."""
    structure = validate_dataframe(frame)
    findings = [
        Issue(code="unknown_columns", message="Extra CSV columns were preserved.", severity="warning")
        if finding.code == "unknown_columns"
        else finding
        for finding in structure.issues
    ]
    findings.extend(_published_row_findings(frame))
    findings.extend(_class_findings(frame, definition))
    findings.extend(
        legacy_winner_findings(frame, snapshot) if snapshot.has_image_history else _inventory_findings(frame, snapshot)
    )
    return tuple(findings)
