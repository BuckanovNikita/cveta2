"""CLI dispatch/behavior smokes for the s3-sync command.

Sync-root override behavior (``--root`` and the ``sync_roots`` config
section) is covered by ``tests/test_sync_root_override.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, ParamValidationError

if TYPE_CHECKING:
    from pathlib import Path

from cveta2.domain.models import ProjectInfo
from cveta2.domain.storage import DownloadStats
from cveta2.interfaces.cli import CliApp
from tests.helpers import (
    assert_clean_s3_exit,
    make_cs_info,
    mock_client_ctx,
    patch_cli_client,
    write_split_config_yaml,
    write_test_config,
)


def _s3_sync_client() -> MagicMock:
    client = mock_client_ctx()
    client.detect_project_cloud_storage.return_value = MagicMock()
    client.sync_project_images.return_value = DownloadStats(downloaded=5, cached=10, failed=0, total=15)
    return client


@pytest.mark.usefixtures("test_config")
def test_s3_sync_no_image_cache_exits() -> None:
    app = CliApp()
    # Match on the identifier, not the surrounding Russian prose: this is what
    # tells the two guards apart, and a copy edit must not break it.
    with pytest.raises(SystemExit, match="image_cache"):
        app.run(["s3-sync"])


def test_s3_sync_falls_back_to_cache_images_root(
    tmp_path: Path,
    test_config: Path,
) -> None:
    """Every configured project is synced, each into its own directory.

    A project known only to ``cache`` lands in ``images_root/<name>``.

    ``s3-sync`` shares the resolution with ``fetch``/``upload``; an explicit
    ``image_cache`` entry still wins over the per-project root.
    """
    write_split_config_yaml(
        test_config,
        project_ids={"project-a": 1, "project-b": 2, "project-c": 3},
        cvat={"host": "http://localhost:8080", "username": "u", "password": "p"},
        image_cache={"project-a": str(tmp_path / "explicit-a")},
        cache={
            "images_root": str(tmp_path / "global"),
            "projects": {
                "project-a": {"images_root": str(tmp_path / "per-project")},
                "project-b": {"images_root": str(tmp_path / "per-project")},
                "project-c": {"ignored_prefix": "raw/"},
            },
        },
    )

    mock_client = _s3_sync_client()
    mock_client.resolve_project_id.side_effect = int
    mock_client.get_project.side_effect = lambda project_id: ProjectInfo(
        id=project_id, name={1: "project-a", 2: "project-b", 3: "project-c"}[project_id]
    )

    with patch_cli_client(mock_client):
        CliApp().run(["s3-sync"])

    calls = mock_client.sync_project_images.call_args_list
    call_dirs = [c[0][1] for c in calls]
    assert call_dirs == [
        tmp_path / "explicit-a",
        tmp_path / "per-project" / "project-b",
        tmp_path / "global" / "project-c",
    ]
    assert [c.kwargs["ignored_prefix"] for c in calls] == [None, None, "raw/"]


@pytest.mark.parametrize("project_args", [[], ["-p", ""], ["-p", " "]], ids=["missing", "empty", "blank"])
def test_s3_sync_root_without_project_exits(
    tmp_path: Path,
    test_config: Path,
    project_args: list[str],
) -> None:
    write_test_config(
        test_config,
        image_cache={"project-a": str(tmp_path / "images-a")},
    )
    client = _s3_sync_client()

    app = CliApp()
    with patch_cli_client(client), pytest.raises(SystemExit, match="--root"):
        app.run(["s3-sync", *project_args, "--root", "s3://bucket/prefix"])

    client.sync_project_images.assert_not_called()


@pytest.mark.parametrize("spec", ["team/Dataset", "1", "dataset", "/Dataset"])
@pytest.mark.parametrize("explicit_cache", [True, False])
def test_s3_sync_uses_canonical_project_settings(
    tmp_path: Path,
    test_config: Path,
    spec: str,
    *,
    explicit_cache: bool,
) -> None:
    from cveta2.adapters.config.settings import CvatConfig
    from cveta2.composition.client import CvatClient
    from tests.fixtures.fake_cvat_api import FakeCvatApi

    write_split_config_yaml(
        test_config,
        project_ids={"original-key": 1},
        cvat={"host": "http://localhost:8080", "username": "u", "password": "p"},
        image_cache={"original-key": str(tmp_path / "explicit")} if explicit_cache else {},
        cache={
            "images_root": str(tmp_path / "global"),
            "projects": {"original-key": {"ignored_prefix": "raw"}},
        },
        sync_roots={"original-key": "s3://override/raw/data"},
    )
    fake = FakeCvatApi.from_tasks([], project_name="Dataset")
    client = CvatClient(CvatConfig(), api=fake)
    sync = MagicMock(return_value=DownloadStats(downloaded=1, cached=0, failed=0, total=1))

    with (
        patch_cli_client(client),
        patch.object(client, "detect_project_cloud_storage", return_value=make_cs_info()),
        patch.object(client, "sync_project_images", sync),
    ):
        CliApp().run(["s3-sync", "-p", spec])

    args, kwargs = sync.call_args
    assert args == (
        1,
        tmp_path / "explicit" if explicit_cache else tmp_path / "global" / "Dataset",
    )
    assert kwargs["ignored_prefix"] == "raw"
    assert kwargs["project_cloud_storage"].bucket == "override"
    assert kwargs["project_cloud_storage"].prefix == "raw/data"
    assert fake.organization_calls == ([spec.split("/", maxsplit=1)[0] or None] if "/" in spec else [])


def test_s3_sync_reports_a_denied_listing_without_traceback(
    tmp_path: Path,
    test_config: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A denied bucket ends the command with a message naming the storage."""
    from cveta2.adapters.config.settings import CvatConfig
    from cveta2.composition.client import CvatClient
    from tests.fixtures.fake_cvat_api import FakeCvatApi
    from tests.fixtures.fake_s3 import FakeS3Client

    denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "ListObjectsV2")

    class _DeniedBucket(FakeS3Client):
        @override
        def list_objects_v2(self, **_request: str) -> dict[str, object]:
            raise denied

    write_test_config(test_config, image_cache={"Dataset": str(tmp_path / "images")})
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _url=None: _DeniedBucket())
    client = CvatClient(CvatConfig(), api=FakeCvatApi.from_tasks([], project_name="Dataset"))

    with (
        patch_cli_client(client),
        patch.object(
            client,
            "detect_project_cloud_storage",
            return_value=make_cs_info(bucket="denied-bucket", prefix="raw/frames"),
        ),
        pytest.raises(SystemExit) as exited,
    ):
        CliApp().run(["s3-sync", "-p", "Dataset"])

    assert_clean_s3_exit(exited, denied, "denied-bucket", "raw/frames")


def test_s3_sync_lets_a_defect_in_an_sdk_call_surface_unchanged(
    tmp_path: Path,
    test_config: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed request is a bug, not an S3 outage: it keeps its own traceback."""
    from cveta2.adapters.config.settings import CvatConfig
    from cveta2.composition.client import CvatClient
    from tests.fixtures.fake_cvat_api import FakeCvatApi
    from tests.fixtures.fake_s3 import FakeS3Client

    defect = ParamValidationError(report="Invalid type for parameter Key, value: None")

    class _MalformedRequest(FakeS3Client):
        @override
        def list_objects_v2(self, **_request: str) -> dict[str, object]:
            raise defect

    write_test_config(test_config, image_cache={"Dataset": str(tmp_path / "images")})
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _url=None: _MalformedRequest())
    client = CvatClient(CvatConfig(), api=FakeCvatApi.from_tasks([], project_name="Dataset"))

    with (
        patch_cli_client(client),
        patch.object(client, "detect_project_cloud_storage", return_value=make_cs_info()),
        pytest.raises(ParamValidationError) as raised,
    ):
        CliApp().run(["s3-sync", "-p", "Dataset"])

    assert raised.value is defect


def test_s3_sync_with_unreadable_objects_exits_naming_the_storage(
    tmp_path: Path,
    test_config: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Listing works but every object read is denied: the command must not succeed."""
    from cveta2.adapters.config.settings import CvatConfig
    from cveta2.composition.client import CvatClient
    from tests.fixtures.fake_cvat_api import FakeCvatApi
    from tests.fixtures.fake_s3 import FakeS3Client

    class _ListOnly(FakeS3Client):
        @override
        def get_object(self, **_request: str) -> dict[str, object]:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "GetObject")

    storage = make_cs_info(bucket="list-only", prefix="raw/frames")
    bucket = _ListOnly({f"list-only/raw/frames/{name}": b"x" for name in ("a.jpg", "b.jpg")})
    write_test_config(test_config, image_cache={"Dataset": str(tmp_path / "images")})
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _url=None: bucket)
    client = CvatClient(CvatConfig(), api=FakeCvatApi.from_tasks([], project_name="Dataset"))

    with (
        patch_cli_client(client),
        patch.object(client, "detect_project_cloud_storage", return_value=storage),
        pytest.raises(SystemExit) as exited,
    ):
        CliApp().run(["s3-sync", "-p", "Dataset"])

    message = exited.value.code
    assert isinstance(message, str)
    assert "s3://list-only/raw/frames" in message
    assert "2 из 2" in message


def test_s3_sync_of_all_projects_finishes_the_rest_then_reports_failures(
    tmp_path: Path,
    test_config: Path,
) -> None:
    """One project's failed objects do not stop the others, but the run still fails."""
    write_test_config(
        test_config,
        image_cache={"project-a": str(tmp_path / "a"), "project-b": str(tmp_path / "b")},
    )
    mock_client = _s3_sync_client()
    mock_client.find_project_by_name.side_effect = [
        ProjectInfo(id=1, name="project-a"),
        ProjectInfo(id=2, name="project-b"),
    ]
    mock_client.detect_project_cloud_storage.side_effect = [
        make_cs_info(bucket="bucket-a", prefix="a"),
        make_cs_info(bucket="bucket-b", prefix="b"),
    ]
    mock_client.sync_project_images.side_effect = [
        DownloadStats(downloaded=1, cached=0, failed=3, total=4),
        DownloadStats(downloaded=2, cached=0, failed=0, total=2),
    ]

    with patch_cli_client(mock_client), pytest.raises(SystemExit) as exited:
        CliApp().run(["s3-sync"])

    assert [c.args[0] for c in mock_client.sync_project_images.call_args_list] == [1, 2]
    message = exited.value.code
    assert isinstance(message, str)
    assert "s3://bucket-a/a" in message
    assert "3 из 4" in message
    assert "bucket-b" not in message


def test_s3_sync_root_overrides_the_storage_of_the_requested_project(
    tmp_path: Path,
    test_config: Path,
) -> None:
    write_test_config(test_config, image_cache={"Dataset": str(tmp_path / "images")})
    mock_client = _s3_sync_client()
    mock_client.detect_project_cloud_storage.return_value = make_cs_info(bucket="project-bucket", prefix="p")

    with patch_cli_client(mock_client):
        CliApp().run(["s3-sync", "-p", "Dataset", "--root", "s3://other-bucket/raw/data"])

    storage = mock_client.sync_project_images.call_args.kwargs["project_cloud_storage"]
    assert (storage.bucket, storage.prefix) == ("other-bucket", "raw/data")


def test_s3_sync_of_all_projects_continues_past_an_unresolvable_project(
    tmp_path: Path,
    test_config: Path,
    capture_logs: list[str],
) -> None:
    """A project CVAT does not know is skipped with a warning; the next one still syncs."""
    from cveta2.domain.errors import Cveta2Error
    from cveta2.domain.models import ProjectInfo

    write_test_config(
        test_config,
        image_cache={"project-a": str(tmp_path / "a"), "project-b": str(tmp_path / "b")},
    )
    mock_client = _s3_sync_client()
    mock_client.detect_project_cloud_storage.return_value = make_cs_info()
    mock_client.find_project_by_name.side_effect = [
        Cveta2Error("проект не найден"),
        ProjectInfo(id=2, name="project-b"),
    ]

    with patch_cli_client(mock_client):
        CliApp().run(["s3-sync"])

    assert [c.args for c in mock_client.sync_project_images.call_args_list] == [(2, tmp_path / "b")]
    assert any("project-a" in line for line in capture_logs)
