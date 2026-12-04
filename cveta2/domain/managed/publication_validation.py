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
    relabelled,
)
from cveta2.domain.managed.publication import PublicationChanges
from cveta2.domain.managed.review import remember_review_repairs
from cveta2.domain.verification.models import Issue, ValidationOptions
from cveta2.domain.verification.schema import schema_issues
from cveta2.domain.verification.validation import validate_dataframe

if TYPE_CHECKING:
    import pandas as pd

    from cveta2.domain.managed.publication import PublicationDraft, PublicationMedia, PublicationParent
    from cveta2.domain.managed.registry import SavedClasses
    from cveta2.domain.verification.models import ValidationResult

CLASS_BLOCKER_CODES = frozenset({FORBIDDEN_CLASS, MISSING_CLASS})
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


def _quarantine_findings(original: pd.DataFrame, classes: SavedClasses) -> list[Issue]:
    """Collect the managed findings whose error sends the row's whole image to review."""
    return [*_source_issues(original), *label_findings(original, classes)]


def _surviving(original: pd.DataFrame, positions: tuple[int, ...], findings: list[Issue]) -> list[tuple[int, int]]:
    """Keep each training-clean row, as (offset, position), whose image no managed finding sends to review.

    Training validation has already decided which errors reject only their own row
    (a duplicate) and which reject the row's whole image; a managed finding always
    rejects the whole image.
    """
    names = original["image_name"].tolist()
    rejected = {
        names[issue.row_position] for issue in findings if issue.severity == "error" and issue.row_position is not None
    }
    return [(offset, position) for offset, position in enumerate(positions) if names[position] not in rejected]


def _merge_validation(
    original: pd.DataFrame, training: ValidationResult, source: list[Issue], media: PublicationMedia
) -> ValidationResult:
    remaining = _surviving(original, training.clean_row_positions, source)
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
    renamed = canonical_labels(original, draft.classes)
    working = relabelled(original, renamed)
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
    if any(issue.row_position is None for issue in _source_issues(original)):
        return validate_dataframe(original)
    working, renamed, canonicalized = _canonicalize(original, draft)
    working["image_path"] = [
        media.paths[position] or f"/.cveta2-external/{position}" for position in range(len(original))
    ]
    metadata = DatasetMetadata(api_url=draft.definition.api_url, classes=_accepted_labels(working))
    training = validate_bundle(working, metadata, inspection=media.inspection, allow_empty_split=True)
    findings = [*_quarantine_findings(original, draft.classes), *canonicalized]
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


def publishable_rows(original: pd.DataFrame, classes: SavedClasses) -> pd.DataFrame | None:
    """Return the rows publication would keep, decided without image files, or ``None`` after a structural error.

    This is ``validate_annotations`` without the image inspection: the same managed
    findings quarantine whole images and the same training profile decides which
    other errors reject a row or its image, with the declared image dimensions in
    place of measured ones. Offline verification counts required classes on these
    rows. A finding that needs the image itself (an unreadable file, a format or
    size the training consumer refuses, dimensions that disagree with the file)
    cannot be decided here, so such rows still count.
    """
    findings = _quarantine_findings(original, classes)
    if any(issue.row_position is None for issue in findings):
        return None
    working = relabelled(original, canonical_labels(original, classes))
    working["image_path"] = [f"/.cveta2-external/{position}" for position in range(len(original))]
    training = validate_dataframe(
        working,
        profile="clearml-yolo",
        options=ValidationOptions(check_images=False, emit_warnings=False),
        allow_empty_split=True,
    )
    if training.structural_errors:
        return None
    return working.iloc[[position for _, position in _surviving(original, training.clean_row_positions, findings)]]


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
    return (*blockers, *class_blockers(validation))


def class_blockers(validation: ValidationResult) -> tuple[str, ...]:
    """Name what the class findings block: the forbidden boxes as one count, then each missing class."""
    blockers = [issue.message for issue in validation.issues if issue.code == MISSING_CLASS]
    forbidden = sum(issue.code == FORBIDDEN_CLASS for issue in validation.issues)
    if forbidden:
        blockers.insert(
            0,
            f"Boxes in dataset.csv of classes that classes.yaml marks is_empty: true: {forbidden}. "
            "Remove them or change the expectations, then verify again.",
        )
    return tuple(blockers)
