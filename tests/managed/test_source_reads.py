"""Managed source observation pins the identity of the bytes actually read."""

from pathlib import Path
from unittest.mock import patch

import boto3
from botocore.response import StreamingBody
from botocore.stub import Stubber

from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.s3.managed_csv import inspect_object, read_object
from cveta2.composition.client import CvatClient
from cveta2.composition.managed_sources import open_sources
from cveta2.domain.managed.metadata import CvatProjectSource, S3CsvSource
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
