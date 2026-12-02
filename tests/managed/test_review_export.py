"""Send managed review diagnostics through the existing upload planning seam."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from cveta2 import ManagedDataset
from cveta2.application.client.upload_mapping import _select_new_issue_rows, build_task_issues, build_upload_shapes
from cveta2.application.ports.dtos import RawJob
from cveta2.application.use_cases.upload.planning import build_upload_plan
from cveta2.domain.upload import BBOX_COLUMNS
from tests.managed.test_verification import make_publication_draft

if TYPE_CHECKING:
    import pytest


def test_review_exports_all_uploadable_boxes_and_only_actionable_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = make_publication_draft(tmp_path, monkeypatch)
    original = directory / "dataset.csv"
    train, val = pd.read_csv(original).to_dict("records")
    five_boxes = ((3, 3, 13, 13), (3.02, 3, 13, 13), (23, 23, 37, 37), (23.02, 23, 37, 37), (-2, 20, 12, 35))
    quarantined_boxes = ((18, 19, 8, 29), (-2, 3, 16, 19))
    rows = [
        {**base, **dict(zip(BBOX_COLUMNS, coords, strict=True))}
        for base, boxes in ((train, five_boxes), (val, quarantined_boxes))
        for coords in boxes
    ]
    pd.DataFrame(rows).to_csv(original, index=False)
    draft_bytes = original.read_bytes()

    preview = ManagedDataset.open(directory).verify(for_publish=True)

    assert not preview.ready
    assert original.read_bytes() == draft_bytes
    plan = build_upload_plan(pd.read_csv(preview.errors_csv), [], labels=["Кромка"])
    frames = {"train.jpg": 0, "val.jpg": 1}
    jobs = [RawJob(id=101, start_frame=0, stop_frame=0), RawJob(id=201, start_frame=1, stop_frame=1)]
    shapes = build_upload_shapes(plan.annotations, frames, {"Кромка": 12}).shapes
    issues = build_task_issues(_select_new_issue_rows(plan.annotations), frames, jobs).issues
    assert len(shapes) == 6
    assert {tuple(shape.points) for shape in shapes if shape.frame == 0} == {
        *five_boxes[:4],
        (0, 20, 12, 35),
    }
    assert [shape.points for shape in shapes if shape.frame == 1] == [[0, 3, 16, 19]]
    assert {(issue.job_id, tuple(issue.position)) for issue in issues} == {
        (101, five_boxes[1]),
        (101, five_boxes[3]),
        (201, (0, 0, 40, 40)),
    }
    overlaps = [issue.message for issue in issues if issue.frame == 0]
    assert len(overlaps) == 2
    assert overlaps[0] == overlaps[1]
    assert "Inspect" in overlaps[0]
    assert any("whole frame" in issue.message for issue in issues if issue.frame == 1)


def test_unplaceable_review_finding_is_preserved_in_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory, _ = make_publication_draft(tmp_path, monkeypatch)
    annotations = directory / "dataset.csv"
    rows = pd.read_csv(annotations)
    Path(str(rows.loc[1, "image_path"])).unlink()
    rows.loc[rows["image_name"].eq("val.jpg"), "bbox_x_tl"] = 2
    rows.to_csv(annotations, index=False)

    preview = ManagedDataset.open(directory).verify(for_publish=True)

    assert not preview.ready
    report = json.loads(preview.report_path.read_text(encoding="utf-8"))
    assert report["unplaced_review_findings"] == [
        {
            "image_name": "val.jpg",
            "row_position": 1,
            "code": "media_unreadable",
            "reason": "Frame dimensions unavailable.",
        }
    ]
    assert pd.read_csv(preview.errors_csv).empty
