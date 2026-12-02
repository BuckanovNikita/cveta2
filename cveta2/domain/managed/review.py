"""Preserve whole-image context and place actionable findings for CVAT review."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

import pandas as pd

from cveta2.domain.models import CSV_COLUMNS
from cveta2.domain.verification.cells import number
from cveta2.domain.verification.models import Issue
from cveta2.domain.verification.schema import BOX_COLUMNS, clip_training_box

if TYPE_CHECKING:
    from collections.abc import Hashable, Mapping

    from cveta2.domain.verification.models import MediaInspection, ValidationResult

type Box = tuple[float, float, float, float]
type CsvRow = dict[Hashable, object]


@dataclass(frozen=True)
class UnplacedFinding:
    """An unresolved finding whose frame or geometry could not be located."""

    image_name: str | None
    row_position: int
    code: str
    reason: str


@dataclass(frozen=True)
class ReviewRows:
    """Rows accepted by the upload flow and evidence for skipped issues."""

    rows: pd.DataFrame
    unplaced: tuple[UnplacedFinding, ...] = ()


@dataclass(frozen=True)
class _PlacedFinding:
    position: int
    image_name: str
    bounds: Box
    comment: str


def _coordinates(row: Mapping[Hashable, object]) -> Box | None:
    values = tuple(number(row.get(column)) for column in BOX_COLUMNS)
    return cast("Box", values) if all(value is not None for value in values) else None


def remember_review_repairs(
    original: pd.DataFrame, validation: ValidationResult, media: MediaInspection
) -> ValidationResult:
    """Keep independently repairable sibling boxes even after whole-image quarantine."""
    if validation.structural_errors:
        return validation
    sizes = {fact.row_position: fact.size for fact in media.rows}
    retained = {position: cells.copy() for position, cells in validation.repaired_cells.items()}
    recorded = {issue.row_position for issue in validation.repairs if issue.code == "bbox_clipped"}
    additions: dict[int, Issue] = {}
    for position in validation.broken_row_positions:
        size = sizes.get(position)
        if size is None or position in recorded:
            continue
        row = original.iloc[position].to_dict()
        if row.get("instance_shape") != "box" or (coordinates := _coordinates(row)) is None:
            continue
        clipped = clip_training_box(coordinates, size)
        if clipped is None:
            continue
        changed = {
            column: new for column, old, new in zip(BOX_COLUMNS, coordinates, clipped, strict=True) if new != old
        }
        retained.setdefault(position, {}).update(changed)
        additions[position] = Issue(
            code="bbox_clipped",
            severity="warning",
            row_position=position,
            columns=tuple(changed),
            message=f"Clipped image-boundary overflow on a review box from {coordinates!r} to {clipped!r}.",
        )
    issues = [
        issue
        for issue in validation.issues
        if issue.code not in {"negative_coordinate", "out_of_bounds"} or issue.row_position not in additions
    ]
    issues.extend(additions.values())
    issues.sort(key=lambda issue: -1 if issue.row_position is None else issue.row_position)
    return replace(validation, issues=tuple(issues), repaired_cells=retained)


def _image_name(row: CsvRow) -> str | None:
    name = row.get("image_name")
    if not isinstance(name, str) or name in {"", ".", ".."} or any(char in name for char in "/\\\x00"):
        return None
    return name


def _frame_sizes(rows: list[CsvRow], media: MediaInspection) -> dict[str, tuple[int, int]]:
    sizes: dict[str, set[tuple[int, int]]] = defaultdict(set)
    for fact in media.rows:
        name = _image_name(rows[fact.row_position])
        if name is not None and fact.size is not None and min(fact.size) > 0:
            sizes[name].add(fact.size)
    return {name: next(iter(extents)) for name, extents in sizes.items() if len(extents) == 1}


def _in_frame(row: CsvRow, size: tuple[int, int]) -> Box | None:
    bounds = _coordinates(row)
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    width, height = size
    return bounds if 0 <= left < right <= width and 0 <= top < bottom <= height else None


def _place_findings(
    rows: list[CsvRow], validation: ValidationResult, sizes: dict[str, tuple[int, int]]
) -> tuple[list[_PlacedFinding], list[UnplacedFinding]]:
    placed: list[_PlacedFinding] = []
    unplaced: list[UnplacedFinding] = []
    for issue in validation.issues:
        position = issue.row_position
        if issue.severity != "error" or issue.code == "image_quarantined" or position is None:
            continue
        row = rows[position]
        name = _image_name(row)
        if name is None:
            unplaced.append(UnplacedFinding(None, position, issue.code, "Frame name unavailable or invalid."))
            continue
        size = sizes.get(name)
        if size is None:
            unplaced.append(UnplacedFinding(name, position, issue.code, "Frame dimensions unavailable."))
            continue
        bounds = _in_frame(row, size)
        comment = f"{issue.message} Inspect this annotation and correct the reported problem."
        if bounds is None:
            bounds = (0, 0, *size)
            comment = f"{issue.message} Inspect the frame and correct the reported problem. "
            comment += "The issue position covers the whole frame."
        placed.append(_PlacedFinding(position, name, bounds, comment))
    return placed, unplaced


def _shape_rows(
    rows: list[CsvRow], selected: set[str], sizes: dict[str, tuple[int, int]]
) -> tuple[list[CsvRow], dict[int, int]]:
    shapes: list[CsvRow] = []
    by_shape: dict[tuple[str, str, Box], int] = {}
    positions: dict[int, int] = {}
    for position, row in enumerate(rows):
        name = _image_name(row)
        label = row.get("instance_label")
        if name is None or name not in selected or not isinstance(label, str) or not label.strip():
            continue
        bounds = _in_frame(row, sizes[name])
        if bounds is None or row.get("instance_shape") != "box":
            continue
        key = (name, label, bounds)
        if key not in by_shape:
            by_shape[key] = len(shapes)
            shapes.append({**row, "issue_text": "", "issue_state": ""})
        positions[position] = by_shape[key]
    return shapes, positions


def _stamp_findings(
    output: list[CsvRow], positions: dict[int, int], rows: list[CsvRow], findings: list[_PlacedFinding]
) -> None:
    seen: set[tuple[str, Box, str]] = set()
    for finding in findings:
        key = (finding.image_name, finding.bounds, finding.comment)
        if key in seen:
            continue
        seen.add(key)
        index = positions.get(finding.position)
        if index is not None and not output[index]["issue_state"] and _coordinates(output[index]) == finding.bounds:
            target = output[index]
        else:
            target = {
                **rows[finding.position],
                **dict(zip(BOX_COLUMNS, finding.bounds, strict=True)),
                "instance_shape": "",
                "instance_label": "",
            }
            output.append(target)
        target.update(issue_state="new", issue_text=finding.comment)


def build_review_rows(original: pd.DataFrame, validation: ValidationResult, media: MediaInspection) -> ReviewRows:
    """Include every uploadable bbox on selected frames and place each unresolved finding."""
    rows: list[CsvRow] = original.to_dict(orient="records")
    for position, cells in validation.repaired_cells.items():
        rows[position].update(cells)
    sizes = _frame_sizes(rows, media)
    findings, unplaced = _place_findings(rows, validation, sizes)
    output, positions = _shape_rows(rows, {finding.image_name for finding in findings}, sizes)
    _stamp_findings(output, positions, rows, findings)
    return ReviewRows(pd.DataFrame(output, columns=CSV_COLUMNS), tuple(unplaced))
