"""Managed source observation pins the identity of the bytes actually read."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.files.cache_folders import SharedCacheFolders
from cveta2.adapters.s3.managed_csv import inspect_object, read_object
from cveta2.application.ports.dtos import RawAnnotations
from cveta2.composition.client import CvatClient
from cveta2.composition.managed_sources import open_sources
from cveta2.domain.managed.metadata import CvatProjectSource, ManagedDatasetError, S3CsvSource
from cveta2.domain.managed.snapshot import ObservedProject
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.fixtures.fake_cvat_project import LoadedFixtures


def test_s3_metadata_only_then_versioned_csv_read(tmp_path: Path) -> None:
    client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test")
    source = S3CsvSource(type="s3-csv", uri="s3://datasets/nested/extra.csv")
    body = b"image_name,instance_label,s3_image_path\n001.jpg,NA,images/001.jpg\n"
    body_path = tmp_path / "response"
    body_path.write_bytes(body)
    params = {"Bucket": "datasets", "Key": "nested/extra.csv"}
    with body_path.open("rb") as stream, Stubber(client) as stub:
        stub.add_response("head_object", {"ETag": '"abc"', "VersionId": "v1"}, params)
        stub.add_response(
            "get_object", {"Body": StreamingBody(stream, len(body)), "VersionId": "v1"}, {**params, "VersionId": "v1"}
        )
        with patch("cveta2.adapters.s3.managed_csv.make_s3_client", return_value=client):
            observed = inspect_object(source)
            identity, frame = read_object(observed)
        stub.assert_no_pending_responses()
    assert identity.version_id == "v1"
    assert frame.to_dict("records") == [
        {"image_name": "001.jpg", "instance_label": "NA", "s3_image_path": "s3://datasets/images/001.jpg"}
    ]


def test_project_inventory_does_not_read_shapes_until_task_selected(normal_fake: LoadedFixtures) -> None:
    fake = FakeCvatApi(normal_fake)
    client = CvatClient(CvatConfig(host="https://cvat.example"), api=fake)
    with (
        patch("cveta2.composition.managed_sources.CvatClient", return_value=client),
        open_sources() as sources,
        patch.object(fake, "get_task_annotations", wraps=fake.get_task_annotations) as shapes,
    ):
        project = sources.inspect(CvatProjectSource(type="cvat-project", project_id=normal_fake.project.id))
        shapes.assert_not_called()
        assert isinstance(project, ObservedProject)
        assert {task.task_id for task in project.tasks} == {task.id for task in normal_fake.tasks}
        task = project.tasks[0]
        assert task.jobs
        _, table = sources.read(project, task.task_id)
        shapes.assert_called_once_with(task.task_id)
        assert set(table["task_id"]) == {task.task_id}


@pytest.mark.parametrize(
    ("change", "retry"),
    [
        ("stage", True),
        ("state", True),
        ("membership", True),
        ("timestamp", False),
        ("ground_truth", False),
        ("consensus_replica", False),
    ],
)
def test_in_flight_job_changes(normal_fake: LoadedFixtures, change: str, *, retry: bool) -> None:
    fake = FakeCvatApi(normal_fake)
    client = CvatClient(CvatConfig(host="https://cvat.example"), api=fake)
    task_id = normal_fake.tasks[0].id
    (job,) = fake.get_task_jobs(task_id)
    get_shapes = fake.get_task_annotations

    def change_during_download(number: int) -> RawAnnotations:
        if change == "stage":
            jobs = [replace(job, stage="validation")]
        elif change == "state":
            jobs = [replace(job, state="in progress")]
        elif change == "timestamp":
            jobs = [replace(job, updated_date="2026-02-02T00:00:00Z")]
        else:
            kind = "annotation" if change == "membership" else change
            jobs = [job, replace(job, id=job.id + 1, type=kind, state="new")]
        fake.jobs[number] = jobs
        return get_shapes(number)

    with (
        patch("cveta2.composition.managed_sources.CvatClient", return_value=client),
        open_sources() as sources,
        patch.object(fake, "get_task_annotations", side_effect=change_during_download),
    ):
        project = sources.inspect(CvatProjectSource(type="cvat-project", project_id=normal_fake.project.id))
        if retry:
            with pytest.raises(ManagedDatasetError, match="Retry the update"):
                sources.read(project, task_id)
        else:
            task = fake.get_task(task_id).model_copy(update={"updated_date": "2026-02-02T00:00:00Z"})
            with patch.object(fake, "get_task", return_value=task):
                _, table = sources.read(project, task_id)
            assert set(table["task_id"]) == {task_id}


def test_selected_task_refreshes_warm_annotation_cache(normal_fake: LoadedFixtures, tmp_path: Path) -> None:
    fake = FakeCvatApi(normal_fake)
    client = CvatClient(CvatConfig(host="https://cvat.example"), api=fake)
    task_id = normal_fake.tasks[0].id
    (job,) = fake.get_task_jobs(task_id)
    first = replace(job, stop_frame=0)
    sibling = replace(job, id=job.id + 1, start_frame=1, state="in progress")
    fake.jobs[task_id] = [first, sibling]
    source = CvatProjectSource(type="cvat-project", project_id=normal_fake.project.id)
    with (
        patch("cveta2.composition.managed_sources.CvatClient", return_value=client),
        patch("cveta2.composition.managed_sources.open_cache_folders", return_value=SharedCacheFolders([tmp_path])),
        patch("cveta2.composition.managed_sources.is_cache_disabled", return_value=False),
        open_sources() as sources,
    ):
        project = sources.inspect(source)
        _, original = sources.read(project, task_id)
        assert original["instance_label"].notna().any()
        assert list(tmp_path.rglob("*.json*"))
        fake.jobs[task_id] = [first, replace(sibling, state="completed")]
        with patch.object(fake, "get_task_annotations", return_value=RawAnnotations()) as shapes:
            _, fresh = sources.read(sources.inspect(source), task_id)
        shapes.assert_called_once_with(task_id)
        assert fresh["instance_label"].fillna("").eq("").all()
