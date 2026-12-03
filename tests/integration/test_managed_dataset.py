"""Replay managed dataset operations against run-owned CVAT, S3 and ClearML inputs."""

import os
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pandas as pd
import pytest
import yaml
from PIL import Image

from cveta2 import Cveta2Error, ManagedDataset
from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.s3 import download
from cveta2.adapters.s3.types import S3Client
from cveta2.adapters.s3.utils import make_s3_client
from cveta2.composition.client import CvatClient
from cveta2.domain.paths import join_s3_key
from cveta2.interfaces.cli import main
from tests.integration.test_e2e import _two_job_task_with_boxes
from tests.integration.test_fetch_skip_validation import _positions
from tests.integration.test_live_shared_cache import _configure, _oracle, _OwnProjects
from tests.integration.test_upload import IMAGE_NAMES, _coco8_search_dirs, _get_project_and_storage
from tests.managed.layout import ROOT_FILES, expect_only_used_classes


@dataclass(frozen=True)
class Scenario:
    projects: tuple[int, int]
    tasks: tuple[int, int]
    reference: str
    object_uri: str
    storage_id: int
    config: CvatConfig
    sync_probe: str

    @property
    def sources(self) -> list[str]:
        return [*(f"cvat:{pid}" for pid in self.projects), self.object_uri]


def _csv_object(name: str, bucket: str, prefix: str = "") -> bytes:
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
                    "s3_image_path": f"s3://{bucket}/{join_s3_key(prefix, name)}",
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
    sync_probe = f"managed-fixtures/{uuid4().hex}.asset"
    probe_key = join_s3_key(storage.prefix, sync_probe)

    def host_s3(endpoint_url: str | None = None) -> S3Client:
        # CVAT stores the pod endpoint. This pytest worker reaches MinIO through the host listener.
        return make_s3_client(os.environ["MINIO_ENDPOINT"] if endpoint_url == storage.endpoint_url else endpoint_url)

    monkeypatch.setattr(download, "make_s3_client", host_s3)
    try:
        ids = projects.create(f"{prefix} older"), projects.create(f"{prefix} newer")
        _configure(tmp_path, isolated_config_path, {"older": ids[0], "newer": ids[1]})
        older = _two_job_task_with_boxes(cfg, ids[0], storage.id, "baseline")
        newer = _two_job_task_with_boxes(cfg, ids[1], storage.id, "replacement")
        s3.put_object(Bucket=storage.bucket, Key=key, Body=_csv_object(IMAGE_NAMES[4], storage.bucket, storage.prefix))
        s3.put_object(Bucket=storage.bucket, Key=probe_key, Body=b"unreferenced object from the sync root")
        yield Scenario(
            ids, (older, newer), f"{prefix}/Steel/defects", f"s3://{storage.bucket}/{key}", storage.id, cfg, sync_probe
        )
    finally:
        s3.delete_object(Bucket=storage.bucket, Key=key)
        s3.delete_object(Bucket=storage.bucket, Key=probe_key)
        projects.remove_all()


def _first_fetch(directory: Path, fixture: Scenario, *, review: bool = True, promote: bool = False) -> ManagedDataset:
    """Run ``dataset init`` on the scenario sources and, with ``review``, expect only the classes it labels.

    The run opts out of annotation promotion unless ``promote`` is set.
    """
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
    if not promote:
        args.append("--no-skip-validation")
    for source in fixture.sources:
        args.extend(("--source", source))
    main(args)
    if review:
        expect_only_used_classes(directory)
    return ManagedDataset.open(directory)


def test_managed_dataset_lifecycle(tmp_path: Path, scenario: Scenario) -> None:
    dataset = _first_fetch(tmp_path / "draft", scenario)
    rows = pd.read_csv(dataset.directory / "dataset.csv")
    assert set(rows.image_name) == set(IMAGE_NAMES[:5])
    assert rows.loc[rows.image_name.isin(IMAGE_NAMES[:4]), "task_id"].eq(scenario.tasks[1]).all()
    assert rows.loc[rows.image_name == IMAGE_NAMES[4], "task_id"].isna().all()
    snapshot = yaml.safe_load((dataset.directory / "snapshot.yaml").read_bytes())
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
    preview_dataset = ManagedDataset.open(preview.preview_directory)
    assert preview_dataset.verify().ready
    preview_csv = preview.preview_directory / "dataset.csv"
    assert set(pd.read_csv(preview_csv).image_name) == set(IMAGE_NAMES[:5])
    assert all(
        (Path(root) / scenario.sync_probe).read_bytes() == b"unreferenced object from the sync root"
        for root in preview_dataset.metadata.images.local_root
    )
    cold_annotations = preview_csv.read_bytes()
    warm = dataset.verify(for_publish=True, output=review)
    assert warm.ready, warm.blockers
    assert warm.preview_directory is not None
    assert (warm.preview_directory / "dataset.csv").read_bytes() == cold_annotations
    refreshed = dataset.update(output=tmp_path / "refreshed", raw=True, save_tasks=True, skip_validation=False)
    for name in snapshot["extended"]["archives"]:
        assert (dataset.directory / name).read_bytes() == (refreshed.directory / name).read_bytes(), name
    refreshed_rows = pd.read_csv(refreshed.directory / "dataset.csv")
    pd.testing.assert_frame_equal(rows, refreshed_rows)

    checked_out = _publish_and_get(dataset, tmp_path / "checkout")
    assert (checked_out.directory / "classes.yaml").read_bytes() == (dataset.directory / "classes.yaml").read_bytes()
    assert checked_out.metadata.clearml.output_uri == f"s3://{os.environ['MINIO_BUCKET']}/.managed-versions"

    _publish_child(checked_out, tmp_path, scenario.reference)


def test_dataset_init_promotes_a_completed_annotation_task(tmp_path: Path, scenario: Scenario) -> None:
    with CvatClient(scenario.config) as client:
        # Images no other source holds, so the task's rows never depend on which task wins an image.
        task = client.create_upload_task(
            project_id=scenario.projects[0],
            name="annotation-finished",
            image_names=IMAGE_NAMES[6:8],
            cloud_storage_id=scenario.storage_id,
            segment_size=1,
        )
        try:
            jobs = client.api.get_task_jobs(task)
            assert len(jobs) == 2
            for job in jobs:
                client.api.update_job(job.id, stage="annotation", state="completed")
            waiting = _positions(client, task)
            assert set(waiting.values()) == {("annotation", "completed")}

            kept = _first_fetch(tmp_path / "kept", scenario, promote=False)
            assert _positions(client, task) == waiting
            in_progress = pd.read_csv(kept.directory / "extended/in_progress.csv.tar.gz")
            assert in_progress.task_id.eq(task).any()
            assert not pd.read_csv(kept.directory / "dataset.csv").task_id.eq(task).any()

            promoted = _first_fetch(tmp_path / "promoted", scenario, promote=True)
            assert _positions(client, task) == dict.fromkeys(waiting, ("acceptance", "completed"))
            assert pd.read_csv(promoted.directory / "dataset.csv").task_id.eq(task).any()
            recorded = pd.read_csv(promoted.directory / "tasks.csv")
            own = recorded.loc[recorded.task_id == task]
            assert set(own.job_id) == set(waiting)
            assert set(zip(own.job_stage, own.job_state, strict=True)) == {("acceptance", "completed")}
        finally:
            client.delete_task(task)


def _payload_bytes(directory: Path) -> dict[str, bytes]:
    snapshot = yaml.safe_load((directory / "snapshot.yaml").read_bytes())
    return {name: (directory / name).read_bytes() for name in (*ROOT_FILES, *snapshot["extended"]["archives"])}


def _publish_and_get(draft: ManagedDataset, output: Path) -> ManagedDataset:
    from clearml import Dataset

    metadata_path = draft.directory / "dataset.yaml"
    metadata = yaml.safe_load(metadata_path.read_bytes())
    metadata["clearml"]["output_uri"] = f"s3://{os.environ['MINIO_BUCKET']}/.managed-versions"
    metadata_path.write_text(yaml.safe_dump(metadata, allow_unicode=True), encoding="utf-8")
    finalized: list[str] = []
    finalize = Dataset.finalize

    def lost_reply(child: Dataset, **options: bool) -> None:
        assert finalize(child, **options)
        finalized.append(str(child.id))
        raise ConnectionError("Stand fixture lost the response after ClearML finalized the child")

    with patch.object(Dataset, "finalize", lost_reply), pytest.raises(Cveta2Error):
        draft.publish()
    assert len(finalized) == 1
    publication = draft.publish()
    assert publication.dataset_id == finalized[0]
    parent = Dataset.get(dataset_id=publication.dataset_id)
    assert parent.is_final()
    reference = f"{parent.project}/{parent.name}"
    main(["dataset", "get", reference, "--output", str(output)])
    checkout = ManagedDataset.open(output)
    assert set(parent.list_files()) == set(_payload_bytes(output))

    with offline(output.parent):
        assert checkout.verify().ready
    return checkout


@contextmanager
def offline(root: Path) -> Iterator[None]:
    """Refuse every socket and hide the caller's environment, home and caches below *root*."""
    with (
        patch.object(socket.socket, "connect", side_effect=AssertionError("offline verification opened a socket")),
        patch.dict(
            os.environ,
            {"HOME": str(root / "empty-home"), "XDG_CACHE_HOME": str(root / "empty-cache")},
            clear=True,
        ),
    ):
        yield


def _publish_child(parent: ManagedDataset, root: Path, reference: str) -> None:
    from clearml import Dataset

    before = _payload_bytes(parent.directory)
    parent_id = str(
        Dataset.get(dataset_project=parent.metadata.clearml.project, dataset_name=parent.metadata.clearml.dataset).id
    )
    output = root / "next draft"
    main(["dataset", "update", reference, "--output", str(output), "--no-skip-validation"])
    draft = ManagedDataset.open(output)
    definition = draft.metadata.model_dump(mode="json", exclude_none=True)
    del definition["clearml"]["output_uri"]
    (output / "dataset.yaml").write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    main(["dataset", "publish", str(output)])
    latest = Dataset.get(dataset_project=parent.metadata.clearml.project, dataset_name=parent.metadata.clearml.dataset)
    assert latest.id != parent_id
    assert latest.get_dependency_graph()[latest.id] == [parent_id]
    child = ManagedDataset.get(version_id=latest.id, output=root / "child")
    assert child.verify().ready
    assert child.metadata.clearml.output_uri is None
    files = _payload_bytes(child.directory)
    assert set(files) == {
        "dataset.yaml",
        "snapshot.yaml",
        "tasks.csv",
        "classes.yaml",
        "dataset.csv",
        "extended/obsolete.csv.tar.gz",
        "extended/in_progress.csv.tar.gz",
        "extended/deleted.csv.tar.gz",
        *(f"extended/sources/source_{index}.csv.tar.gz" for index in range(len(parent.metadata.sources))),
    }
    assert set(latest.list_files()) == set(files)
    again = ManagedDataset.get(version_id=parent_id, output=root / "parent again")
    assert _payload_bytes(again.directory) == before
