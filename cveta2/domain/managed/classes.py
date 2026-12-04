"""The class check that offline verification and publication share.

Both resolve box labels against the saved ``classes.yaml`` of the generation and
never consult the class API. A box of a class marked ``is_empty: true`` and a box
whose label is ambiguous or unknown are row findings that send the whole image to
review. Each class marked ``is_empty: false`` needs at least one box among the
rows that remain publishable after every quarantine decision.

Managed update uses the same resolution to rewrite merged labels to the current
class names of the registry it has just refreshed.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from cveta2.domain.managed.registry import AmbiguousLabel, LabelResolver
from cveta2.domain.verification.cells import is_missing
from cveta2.domain.verification.models import Issue

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pandas as pd

    from cveta2.domain.managed.registry import ClassExpectation, SavedClasses

FORBIDDEN_CLASS = "forbidden_class"
AMBIGUOUS_CLASS = "ambiguous_class"
UNKNOWN_CLASS = "unknown_class"
MISSING_CLASS = "missing_class"
_LABEL = ("instance_label",)


def _describe(entry: ClassExpectation) -> str:
    retired = " (retired)" if entry.retired else ""
    return f"class {entry.api.number} {entry.api.name!r}{retired}"


def _boxes(frame: pd.DataFrame) -> Iterator[tuple[int, str]]:
    """Yield the position and label of every row that describes a labelled box."""
    if "instance_label" not in frame:
        return
    shapes = frame["instance_shape"].tolist() if "instance_shape" in frame else [None] * len(frame)
    for position, (shape, label) in enumerate(zip(shapes, frame["instance_label"], strict=True)):
        if isinstance(label, str) and not is_missing(label) and (is_missing(shape) or shape == "box"):
            yield position, label


def label_findings(frame: pd.DataFrame, classes: SavedClasses) -> tuple[Issue, ...]:
    """Locate every box of an ``is_empty: true`` class and every box whose label does not resolve."""
    resolver = LabelResolver(classes)
    issues: list[Issue] = []
    for position, label in _boxes(frame):
        entry = resolver.identify(label)
        if entry is None:
            issues.append(
                Issue(
                    code=UNKNOWN_CLASS,
                    message="The box label matches no class in classes.yaml. Review the image.",
                    row_position=position,
                    columns=_LABEL,
                )
            )
        elif isinstance(entry, AmbiguousLabel):
            candidates = ", ".join(_describe(match) for match in classes.classes if match.api.number in entry.numbers)
            issues.append(
                Issue(
                    code=AMBIGUOUS_CLASS,
                    message=f"The box label is an old name of several classes in classes.yaml: {candidates}. "
                    "Review the image.",
                    row_position=position,
                    columns=_LABEL,
                )
            )
        elif entry.is_empty:
            issues.append(
                Issue(
                    code=FORBIDDEN_CLASS,
                    message=f"The box belongs to {_describe(entry)}, which classes.yaml marks is_empty: true. "
                    "Remove the box or change the expectation.",
                    row_position=position,
                    columns=_LABEL,
                )
            )
    return tuple(issues)


def _renames(frame: pd.DataFrame, classes: SavedClasses) -> Iterator[tuple[int, str, ClassExpectation, str]]:
    """Yield the position, label, class and current name of each box whose label is not that name yet."""
    resolver = LabelResolver(classes)
    for position, label in _boxes(frame):
        entry = resolver.identify(label)
        if entry is None or isinstance(entry, AmbiguousLabel):
            continue
        canonical = resolver.canonical(label)
        if canonical is not None and canonical != label:
            yield position, label, entry, canonical


def canonical_labels(frame: pd.DataFrame, classes: SavedClasses) -> dict[int, str]:
    """Return the positions of boxes whose label is to be written as the class's current name."""
    return {position: canonical for position, _, _, canonical in _renames(frame, classes)}


def relabelled(frame: pd.DataFrame, labels: dict[int, str]) -> pd.DataFrame:
    """Return a copy of the rows with the label at each position replaced."""
    working = frame.copy()
    if labels:
        working["instance_label"] = working["instance_label"].astype(object)
        column = list(working.columns).index("instance_label")
        for position, name in labels.items():
            working.iloc[position, column] = name
    return working


def rewrite_labels(frame: pd.DataFrame, classes: SavedClasses) -> tuple[pd.DataFrame, tuple[str, ...]]:
    """Write each box label that identifies one class as the class's current name, as managed update does.

    Ambiguous and unknown labels stay for image review. The input frame is returned
    itself when no label changes. The report has one line per registry number and
    former label, in registry and label order.
    """
    renames = list(_renames(frame, classes))
    if not renames:
        return frame, ()
    counts = Counter((entry.api.number, label, canonical) for _, label, entry, canonical in renames)
    report = tuple(
        f"#{number} label {label!r} → {canonical!r} in {count} {'box' if count == 1 else 'boxes'}"
        for (number, label, canonical), count in sorted(counts.items())
    )
    return relabelled(frame, {position: canonical for position, _, _, canonical in renames}), report


def missing_classes(rows: pd.DataFrame, classes: SavedClasses) -> tuple[Issue, ...]:
    """Report each ``is_empty: false`` class without a box among the publishable rows."""
    resolver = LabelResolver(classes)
    present = {
        entry.api.number
        for _, label in _boxes(rows)
        if (entry := resolver.identify(label)) is not None and not isinstance(entry, AmbiguousLabel)
    }
    return tuple(
        Issue(
            code=MISSING_CLASS,
            message=f"classes.yaml requires {_describe(entry)} (is_empty: false), "
            "but no valid box of it remains for publication.",
        )
        for entry in classes.classes
        if not entry.is_empty and entry.api.number not in present
    )
