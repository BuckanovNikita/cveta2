"""Read back managed review boxes and localized issues from a real CVAT task."""

from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import pandas as pd
from cvat_sdk.core.helpers import get_paginated_collection

from cveta2 import ManagedDataset
from cveta2.adapters.cvat.sdk_adapter import SdkCvatApiAdapter
from cveta2.adapters.cvat.storage import parse_cloud_storage
from cveta2.domain.verification.schema import BOX_COLUMNS
from cveta2.interfaces.cli import main
from tests.integration.conftest import _make_sdk_client
from tests.integration.test_managed_dataset import Scenario, _first_fetch, scenario
from tests.integration.test_upload import IMAGE_NAMES, _coco8_search_dirs, _cs_info_for_host

__all__ = ["scenario"]

if TYPE_CHECKING:
    from cveta2.adapters.execution.progress import ProgressEvent
    from cveta2.domain.storage import CloudStorageInfo

_FIRST, _SECOND = IMAGE_NAMES[:2]
_BOXES = (
    (10.0, 10.0, 30.0, 30.0),
    (10.05, 10.0, 30.0, 30.0),
    (40.0, 10.0, 60.0, 30.0),
    (40.05, 10.0, 60.0, 30.0),
    (-2.0, 50.0, 12.0, 70.0),
)
_SIBLING = (5.0, 6.0, 18.0, 20.0)


def _edited_review_input(dataset: ManagedDataset) -> tuple[float, float]:
    """Keep the source identities and edit only what a reviewer can change."""
    csv_path = dataset.directory / "dataset.csv"
    rows = pd.read_csv(csv_path)
    rows["split"] = rows.image_name.map(lambda name: "val" if name == IMAGE_NAMES[3] else "train")
    first = rows.loc[rows.image_name == _FIRST].iloc[0].to_dict()
    second = rows.loc[rows.image_name == _SECOND].iloc[0].to_dict()
    additions = [first | dict(zip(BOX_COLUMNS, bbox, strict=True)) for bbox in _BOXES] + [
        second | {"instance_shape": "box", "instance_label": "person"} | dict(zip(BOX_COLUMNS, bbox, strict=True))
        for bbox in (_SIBLING, (40.0, 40.0, None, 60.0))
    ]
    kept = rows.loc[~rows.image_name.isin((_FIRST, _SECOND))]
    pd.concat([kept, pd.DataFrame(additions)], ignore_index=True).to_csv(csv_path, index=False)
    return float(second["image_width"]), float(second["image_height"])


def _readback(project: int, name: str, expected_comments: dict[tuple[str, tuple[float, ...]], str]) -> None:
    with _make_sdk_client() as sdk:
        adapter = SdkCvatApiAdapter(sdk)
        task = next(task for task in adapter.get_project_tasks(project) if task.name == name)
        frames = {
            index: Path(frame.name).name for index, frame in enumerate(adapter.get_task_data_meta(task.id).frames)
        }
        jobs = adapter.get_task_jobs(task.id)
        assert len(jobs) == 2
        assert {job.start_frame for job in jobs} == set(frames)
        assert all(job.start_frame == job.stop_frame for job in jobs)
        jobs_by_frame = {job.start_frame: job.id for job in jobs}
        labels = {label.id: label.name for label in adapter.get_task_labels(task.id)}
        shapes = adapter.get_task_annotations(task.id).shapes
        assert all(shape.type == "rectangle" for shape in shapes)
        observed = Counter((frames[shape.frame], labels[shape.label_id], tuple(shape.points)) for shape in shapes)
        expected = Counter({(_FIRST, "person", bbox): 1 for bbox in (*_BOXES[:4], (0.0, 50.0, 12.0, 70.0))})
        expected[(_SECOND, "person", _SIBLING)] = 1
        assert observed == expected

        raw_issues = get_paginated_collection(sdk.api_client.issues_api.list_endpoint, task_id=task.id)
        assert len(raw_issues) == 3
        assert all(issue.job == jobs_by_frame[issue.frame] for issue in raw_issues)
        issues = adapter.get_task_issues(task.id)
        assert len(issues) == 3
        assert all(not issue.resolved and len(issue.comments) == 1 for issue in issues)
        assert {
            (frames[issue.frame], tuple(issue.position)): issue.comments[0] for issue in issues
        } == expected_comments


def _host_storage(raw: object) -> "CloudStorageInfo":
    return _cs_info_for_host(parse_cloud_storage(raw))


def run_review_upload(tmp_path: Path, fixture: Scenario) -> None:
    """Create the review from a real draft, upload explicitly and read it back."""
    dataset = _first_fetch(tmp_path / "draft", fixture)
    width, height = _edited_review_input(dataset)
    preview = dataset.verify(for_publish=True, output=tmp_path / "review")
    assert preview.validation is not None
    assert {item.code for item in preview.validation.repairs} == {"bbox_clipped"}
    assert _SECOND in preview.changes.quarantined_images
    review = pd.read_csv(preview.errors_csv, keep_default_na=False)
    comments = {
        (row[0], tuple(float(value) for value in row[1:-1])): row[-1]
        for row in review.loc[review.issue_state == "new", ["image_name", *BOX_COLUMNS, "issue_text"]].itertuples(
            index=False, name=None
        )
    }
    assert comments.keys() == {
        (_FIRST, _BOXES[1]),
        (_FIRST, _BOXES[3]),
        (_SECOND, (0.0, 0.0, width, height)),
    }, preview.report_path.read_text(encoding="utf-8")
    assert all("overlap" in comments[_FIRST, box].casefold() for box in (_BOXES[1], _BOXES[3]))
    assert "frame" in comments[_SECOND, (0.0, 0.0, width, height)].casefold()

    project = fixture.projects[1]
    name = "review-generated-findings"
    image_dir = next(path for path in _coco8_search_dirs() if (path / _FIRST).is_file() and (path / _SECOND).is_file())
    events: list[ProgressEvent] = []
    with (
        ManagedDataset.observe_progress(events.append),
        patch("cveta2.adapters.cvat.sdk_adapter.parse_cloud_storage", _host_storage),
    ):
        main(
            [
                "upload",
                "-p",
                str(project),
                "-d",
                str(preview.errors_csv),
                "--labels",
                "all",
                "--name",
                name,
                "--image-dir",
                str(image_dir),
                "--segment-size",
                "1",
            ]
        )
    issue_events = [event for event in events if "замечаний" in event.stage]
    assert issue_events[0].status == "started"
    assert issue_events[-1].status == "finished"
    _readback(project, name, comments)


def test_managed_review_upload(tmp_path: Path, scenario: Scenario) -> None:
    run_review_upload(tmp_path, scenario)
