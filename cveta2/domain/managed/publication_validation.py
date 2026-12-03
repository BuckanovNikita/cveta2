"""Apply existing training verification to a managed draft with inspected media."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from cveta2.domain.bundle.models import ClassInfo, DatasetMetadata
from cveta2.domain.bundle.splits import changed_splits, published_splits
from cveta2.domain.bundle.validation import trainability_gaps, validate_bundle
from cveta2.domain.managed.classes import (
    FORBIDDEN_CLASS,
    MISSING_CLASS,
    canonical_labels,
    label_findings,
    missing_classes,
)
from cveta2.domain.managed.publication import PublicationChanges
from cveta2.domain.managed.review import remember_review_repairs
from cveta2.domain.verification.models import Issue
from cveta2.domain.verification.schema import schema_issues
from cveta2.domain.verification.validation import validate_dataframe

if TYPE_CHECKING:
    import pandas as pd

    from cveta2.domain.managed.publication import PublicationDraft, PublicationMedia, PublicationParent
    from cveta2.domain.verification.models import ValidationResult

_SPLITS = frozenset({"train", "val", "test"})
_TRAINABILITY = {
    "train_images": "Required train split has no valid images.",
    "val_images": "Required val split has no valid images.",
    "train_box": "At least one valid training box is required.",
}


def _named_images(frame: pd.DataFrame) -> set[str]:
    return {name for name in frame.get("image_name", []) if isinstance(name, str) and name}


def _source_issues(frame: pd.DataFrame) -> list[Issue]:
    """Check source columns whose meaning the training profile does not cover."""
    issues = [issue for issue in schema_issues(frame, "cveta2") if issue.code != "negative_coordinate"]
    if "instance_shape" in frame:
        issues.extend(
            Issue(
                code="deleted_image",
                message="A publication row must describe a box or a negative image.",
                row_position=position,
                columns=("instance_shape",),
            )
            for position, shape in enumerate(frame["instance_shape"])
            if shape == "deleted"
        )
    return issues


def _merge_validation(
    original: pd.DataFrame, training: ValidationResult, source: list[Issue], media: PublicationMedia
) -> ValidationResult:
    names = original["image_name"].tolist()
    rejected = {
        names[issue.row_position] for issue in source if issue.severity == "error" and issue.row_position is not None
    }
    remaining = [
        (offset, position)
        for offset, position in enumerate(training.clean_row_positions)
        if names[position] not in rejected
    ]
    positions = tuple(position for _, position in remaining)
    clean = training.clean.iloc[[offset for offset, _ in remaining]].copy()
    clean["image_path"] = [media.paths[position] for position in positions]
    broken = tuple(sorted(set(range(len(original))) - set(positions)))
    # Where the source and training profiles report the same problem, retain one
    # positional finding for review.
    issues = {(issue.code, issue.row_position, issue.columns): issue for issue in (*source, *training.issues)}
    return replace(
        training,
        clean=clean,
        broken=original.iloc[list(broken)].copy(),
        clean_row_positions=positions,
        broken_row_positions=broken,
        issues=tuple(
            sorted(issues.values(), key=lambda issue: -1 if issue.row_position is None else issue.row_position)
        ),
        clean_image_count=len(_named_images(clean)),
    )


def _canonicalize(original: pd.DataFrame, draft: PublicationDraft) -> tuple[pd.DataFrame, dict[int, str], list[Issue]]:
    """Write each resolved label as its class's current name and record the repair."""
    working = original.copy()
    renamed = canonical_labels(original, draft.classes)
    if renamed:
        working["instance_label"] = working["instance_label"].astype(object)
        column = list(working.columns).index("instance_label")
        for position, name in renamed.items():
            working.iloc[position, column] = name
    repairs = [
        Issue(
            code="class_canonicalized",
            message=f"Canonicalized class {original.iloc[position]['instance_label']!r} to {name!r}.",
            severity="warning",
            row_position=position,
            columns=("instance_label",),
        )
        for position, name in renamed.items()
    ]
    return working, renamed, repairs


def _accepted_labels(frame: pd.DataFrame) -> dict[str, ClassInfo]:
    """Let training validation accept every label; the saved registry already decided each one."""
    labels = dict.fromkeys(label for label in frame.get("instance_label", []) if isinstance(label, str) and label)
    return {label: ClassInfo(prod_id=index) for index, label in enumerate(labels)}


def validate_annotations(draft: PublicationDraft, media: PublicationMedia) -> ValidationResult:
    """Check source structure and saved class expectations, canonicalize labels and quarantine broken images.

    Boxes whose class ``classes.yaml`` marks empty, or whose label is ambiguous or
    unknown, quarantine their image. After every quarantine decision each required
    class needs a box among the cleaned rows; a missing one is a dataset-level error.
    """
    original = draft.annotations
    source = _source_issues(original)
    if any(issue.row_position is None for issue in source):
        return validate_dataframe(original)
    working, renamed, canonicalized = _canonicalize(original, draft)
    working["image_path"] = [
        media.paths[position] or f"/.cveta2-external/{position}" for position in range(len(original))
    ]
    metadata = DatasetMetadata(api_url=draft.definition.api_url, classes=_accepted_labels(working))
    training = validate_bundle(working, metadata, inspection=media.inspection, allow_empty_split=True)
    findings = [*source, *label_findings(original, draft.classes), *canonicalized]
    validation = _merge_validation(original, training.result, findings, media)
    repaired = {position: cells.copy() for position, cells in validation.repaired_cells.items()}
    for position, name in renamed.items():
        repaired.setdefault(position, {})["instance_label"] = name
    if not validation.structural_errors:
        # Appended after the merge, which keeps one finding per code and row: each class stays its own error.
        missing = missing_classes(validation.clean, draft.classes)
        validation = replace(validation, issues=(*missing, *validation.issues))
    validation = replace(validation, repaired_cells=repaired)
    return remember_review_repairs(original, validation, media.inspection)


def publication_changes(
    draft: PublicationDraft, validation: ValidationResult, parent: PublicationParent | None
) -> PublicationChanges:
    """Summarize the cleaned publication against the parent or an empty baseline."""
    current = validation.clean
    before = _named_images(parent.annotations) if parent else set()
    after = _named_images(current)
    removed = _named_images(draft.annotations) - after
    published = published_splits(parent.annotations) if parent else {}
    pending = tuple(
        sorted(
            _named_images(draft.annotations[draft.annotations["split"].eq("")])
            if "split" in draft.annotations
            else _named_images(draft.annotations)
        )
    )
    return PublicationChanges(
        added_images=tuple(sorted(after - before)),
        removed_images=tuple(sorted(before - after)),
        split_changes=changed_splits(current, published),
        missing_split_images=pending,
        quarantined_images=tuple(sorted(removed)),
        autofixes=len(validation.repairs),
    )


def publication_blockers(
    draft: PublicationDraft, validation: ValidationResult, changes: PublicationChanges, *, force_resplit: bool
) -> tuple[str, ...]:
    """Require usable training data and a deliberate change to published splits."""
    blockers: list[str] = []
    if validation.structural_errors:
        blockers.append("dataset.csv has structural validation errors.")
    if changes.missing_split_images:
        blockers.append("Pending split for: " + ", ".join(changes.missing_split_images))
    if "split" in draft.annotations and any(split and split not in _SPLITS for split in draft.annotations["split"]):
        blockers.append("Every split must be train, val or test.")
    if validation.clean.empty:
        blockers.append("No valid images remain for publication.")
    elif not changes.missing_split_images:
        blockers.extend(_TRAINABILITY[gap] for gap in trainability_gaps(validation.clean))
    if changes.split_changes and not force_resplit:
        blockers.append("Published splits changed. Use --force-resplit to confirm the new assignments.")
    forbidden = sum(issue.code == FORBIDDEN_CLASS for issue in validation.issues)
    if forbidden:
        blockers.append(
            f"dataset.csv has {forbidden} boxes of classes that classes.yaml marks is_empty: true. "
            "Remove the boxes or change the expectations, then verify again."
        )
    blockers.extend(issue.message for issue in validation.issues if issue.code == MISSING_CLASS)
    return tuple(blockers)
