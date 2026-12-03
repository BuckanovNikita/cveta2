"""Verification of managed annotations against recorded local evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cveta2.domain.managed.classes import label_findings, missing_classes
from cveta2.domain.managed.snapshot import ObservedProject
from cveta2.domain.verification.cells import is_missing, nonnegative_id
from cveta2.domain.verification.models import Issue
from cveta2.domain.verification.validation import validate_dataframe

if TYPE_CHECKING:
    import pandas as pd

    from cveta2.domain.managed.registry import SavedClasses
    from cveta2.domain.managed.snapshot import FetchSnapshot

# Row findings that do not quarantine an image at publication: a pending split is
# a blocker of its own and a box overflowing the image is clipped.
_NOT_QUARANTINED = frozenset({"pending_split", "negative_coordinate", "out_of_bounds"})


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
            message="The row requires an eligible CVAT task ID from tasks.csv.",
            row_position=position,
            columns=("task_id",),
        )
        for position, value in enumerate(frame.reindex(columns=["task_id"]).task_id)
        if nonnegative_id(value) not in eligible
    ]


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


def _publishable(frame: pd.DataFrame, findings: list[Issue]) -> pd.DataFrame:
    """Leave out every image that a row finding sends to review, as publication would."""
    rejected = {
        issue.row_position
        for issue in findings
        if issue.severity == "error" and issue.row_position is not None and issue.code not in _NOT_QUARANTINED
    }
    names = frame["image_name"].tolist() if "image_name" in frame else [None] * len(frame)
    quarantined = {names[position] for position in rejected if isinstance(names[position], str) and names[position]}
    keep = [
        position
        for position, name in enumerate(names)
        if position not in rejected and not (isinstance(name, str) and name in quarantined)
    ]
    return frame.iloc[keep]


def verify_annotations(frame: pd.DataFrame, classes: SavedClasses, snapshot: FetchSnapshot) -> tuple[Issue, ...]:
    """Validate complete annotation rows using only the captured payload and its saved classes."""
    structure = validate_dataframe(frame)
    findings = [
        Issue(code="unknown_columns", message="Extra CSV columns were preserved.", severity="warning")
        if finding.code == "unknown_columns"
        else finding
        for finding in structure.issues
    ]
    findings.extend(_published_row_findings(frame))
    findings.extend(label_findings(frame, classes))
    findings.extend(_inventory_findings(frame, snapshot))
    findings.extend(missing_classes(_publishable(frame, findings), classes))
    return tuple(findings)
