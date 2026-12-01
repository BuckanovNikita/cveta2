"""Replay managed dataset operations against run-owned CVAT, S3 and ClearML inputs."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
import yaml
from PIL import Image

from cveta2 import ManagedDataset
from cveta2.adapters.config.settings import CvatConfig
from cveta2.interfaces.cli import main
from tests.integration.test_e2e import _two_job_task_with_boxes
from tests.integration.test_live_shared_cache import _configure, _oracle, _OwnProjects
from tests.integration.test_upload import IMAGE_NAMES, _coco8_search_dirs, _get_project_and_storage


@dataclass(frozen=True)
class Scenario:
    projects: tuple[int, int]
    tasks: tuple[int, int]
    reference: str
    object_uri: str
    storage_id: int
    config: CvatConfig

    @property
    def sources(self) -> list[str]:
        return [*(f"cvat:{pid}" for pid in self.projects), self.object_uri]


def _csv_object(name: str, bucket: str) -> bytes:
    image_path = next(path / name for path in _coco8_search_dirs() if (path / name).is_file())
    with Image.open(image_path) as image:
        width, height = image.size
    return (
        pd.DataFrame(
            [
                {
                    "image_name": name,
                    "image_width": width,
                    "image_height": height,
                    "instance_shape": "box",
                    "instance_label": "person",
                    "bbox_x_tl": 1,
                    "bbox_y_tl": 1,
                    "bbox_x_br": 9,
                    "bbox_y_br": 9,
                    "s3_image_path": f"s3://{bucket}/{name}",
                }
            ]
        )
        .to_csv(index=False)
        .encode()
    )


@pytest.fixture
def scenario(tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Scenario]:
    _, _, storage, cfg = _get_project_and_storage()
    for target, source in (
        ("AWS_ENDPOINT_URL_S3", "MINIO_ENDPOINT"),
        ("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY"),
        ("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY"),
        ("AWS_DEFAULT_REGION", "MINIO_REGION"),
    ):
        monkeypatch.setenv(target, os.environ[source])
    projects = _OwnProjects(storage.id)
    s3 = _oracle()
    prefix = f"{storage.bucket} managed-{uuid4().hex[:8]}"
    key = f"managed-fixtures/{uuid4().hex}.csv"
    try:
        ids = projects.create(f"{prefix} older"), projects.create(f"{prefix} newer")
        _configure(tmp_path, isolated_config_path, {"older": ids[0], "newer": ids[1]})
        older = _two_job_task_with_boxes(cfg, ids[0], storage.id, "baseline")
        newer = _two_job_task_with_boxes(cfg, ids[1], storage.id, "replacement")
        s3.put_object(Bucket=storage.bucket, Key=key, Body=_csv_object(IMAGE_NAMES[4], storage.bucket))
        yield Scenario(ids, (older, newer), f"{prefix}/Steel/defects", f"s3://{storage.bucket}/{key}", storage.id, cfg)
    finally:
        s3.delete_object(Bucket=storage.bucket, Key=key)
        projects.remove_all()


def _first_fetch(directory: Path, fixture: Scenario) -> ManagedDataset:
    project, name = fixture.reference.rsplit("/", 1)
    args = [
        "dataset",
        "init",
        str(directory),
        "--clearml-project",
        project,
        "--dataset-name",
        name,
        "--api-url",
        os.environ["CLASS_API_URL"],
        "--raw",
        "--save-tasks",
    ]
    for source in fixture.sources:
        args.extend(("--source", source))
    main(args)
    return ManagedDataset.open(directory)


def test_managed_dataset_lifecycle(tmp_path: Path, scenario: Scenario) -> None:
    dataset = _first_fetch(tmp_path / "draft", scenario)
    rows = pd.read_csv(dataset.directory / "dataset.csv")
    assert set(rows.image_name) == set(IMAGE_NAMES[:5])
    assert rows.loc[rows.image_name.isin(IMAGE_NAMES[:4]), "task_id"].eq(scenario.tasks[1]).all()
    assert rows.loc[rows.image_name == IMAGE_NAMES[4], "task_id"].isna().all()
    snapshot = yaml.safe_load((dataset.directory / "tasks.yaml").read_bytes())
    for task in scenario.tasks:
        table = pd.read_csv(dataset.directory / f"extended/.tasks/task_{task}.csv.tar.gz")
        assert set(table["image_name"]) == set(IMAGE_NAMES[:4])
    assert len(snapshot["sources"]) == 3
    original = (dataset.directory / "dataset.csv").read_bytes()
    review = tmp_path / "first-review"
    blocked = dataset.verify(for_publish=True, output=review)
    assert not blocked.ready
    assert set(blocked.changes.missing_split_images) == set(IMAGE_NAMES[:5])
    assert (dataset.directory / "dataset.csv").read_bytes() == original
    rows["split"] = rows.image_name.map(lambda name: "val" if name == IMAGE_NAMES[3] else "train")
    rows.to_csv(dataset.directory / "dataset.csv", index=False)
    preview = dataset.verify(for_publish=True, output=review)
    assert preview.ready, (preview.blockers, preview.report_path.read_text())
    assert preview.errors_csv.is_file()
    assert preview.preview_directory is not None
    assert ManagedDataset.open(preview.preview_directory).verify().ready
    refreshed = dataset.update(output=tmp_path / "refreshed", raw=True, save_tasks=True)
    for name in snapshot["extended"]["archives"]:
        assert (dataset.directory / name).read_bytes() == (refreshed.directory / name).read_bytes(), name
    refreshed_rows = pd.read_csv(refreshed.directory / "dataset.csv")
    pd.testing.assert_frame_equal(rows, refreshed_rows)
