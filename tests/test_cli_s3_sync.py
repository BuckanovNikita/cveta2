"""CLI dispatch/behavior smokes for the s3-sync command.

Sync-root override behavior (``--root`` and the ``sync_roots`` config
section) is covered by ``tests/test_sync_root_override.py``.
"""

from __future__ import annotations

import os
from pathlib import PurePosixPath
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


_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")


def _folders_config(config: Path, tmp_path: Path, **sections: object) -> tuple[Path, Path]:
    """Write a configuration whose global file lists two existing shared cache folders."""
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    write_split_config_yaml(
        config,
        project_ids={"proj": 1},
        cvat={"organization": "my-team", "username": "u", "password": "p"},
        global_sections={"cache_folders": [str(a), str(b)]},
        **sections,
    )
    return a, b


def _folders_client() -> MagicMock:
    client = mock_client_ctx(project_id=1)
    client.organization = "my-team"
    client.detect_project_cloud_storage.return_value = make_cs_info(bucket="bkt", prefix="data")
    client.sync_project_images_to_folders.return_value = DownloadStats(downloaded=1, total=1)
    return client


def test_s3_sync_without_project_stops_when_folders_configured(tmp_path: Path, isolated_config_path: Path) -> None:
    _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    with patch_cli_client(client), pytest.raises(SystemExit) as caught:
        CliApp().run(["s3-sync"])
    assert "--project" in str(caught.value.code)
    assert "cache_folders" in str(caught.value.code)
    client.sync_project_images_to_folders.assert_not_called()
    client.__enter__.assert_not_called()


def test_s3_sync_with_project_fills_every_writable_folder(tmp_path: Path, isolated_config_path: Path) -> None:
    a, b = _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    with patch_cli_client(client):
        CliApp().run(["s3-sync", "--project", "proj"])
    folders, relative_dir = client.sync_project_images_to_folders.call_args.args[1:3]
    assert folders.writable() == (a, b)
    assert relative_dir == PurePosixPath("images/my-team/proj.1")
    assert client.sync_project_images_to_folders.call_args.args[0] == 1
    storage = client.sync_project_images_to_folders.call_args.kwargs["project_cloud_storage"]
    assert (storage.bucket, storage.prefix) == ("bkt", "data")
    client.sync_project_images.assert_not_called()


def test_s3_sync_org_project_spec_uses_that_organization_directory(tmp_path: Path, isolated_config_path: Path) -> None:
    _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    client.set_organization.side_effect = lambda org: setattr(client, "organization", org)
    with patch_cli_client(client):
        CliApp().run(["s3-sync", "--project", "other-org/proj"])
    assert client.sync_project_images_to_folders.call_args.args[2] == PurePosixPath("images/other-org/proj.1")


def test_s3_sync_personal_workspace_spec_uses_the_empty_organization_directory(
    tmp_path: Path, isolated_config_path: Path
) -> None:
    _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    client.set_organization.side_effect = lambda org: setattr(client, "organization", org)
    with patch_cli_client(client):
        CliApp().run(["s3-sync", "--project", "/proj"])
    assert client.sync_project_images_to_folders.call_args.args[2] == PurePosixPath("images/%empty/proj.1")


@_SKIP_ROOT
def test_s3_sync_stops_when_no_folder_is_writable(tmp_path: Path, isolated_config_path: Path) -> None:
    a, b = _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    a.chmod(0o555)
    b.chmod(0o555)
    with patch_cli_client(client), pytest.raises(SystemExit) as caught:
        CliApp().run(["s3-sync", "--project", "proj"])
    assert "cache_folders" in str(caught.value.code)
    client.sync_project_images_to_folders.assert_not_called()


def test_s3_sync_root_differing_from_configured_root_warns(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
) -> None:
    _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    with patch_cli_client(client):
        CliApp().run(["s3-sync", "--project", "proj", "--root", "s3://bkt/elsewhere"])
    assert len([m for m in capture_logs if "--root отличается" in m]) == 1
    storage = client.sync_project_images_to_folders.call_args.kwargs["project_cloud_storage"]
    assert (storage.bucket, storage.prefix) == ("bkt", "elsewhere")


def test_s3_sync_root_equal_to_the_project_root_does_not_warn(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
) -> None:
    _folders_config(isolated_config_path, tmp_path)
    client = _folders_client()
    with patch_cli_client(client):
        CliApp().run(["s3-sync", "--project", "proj", "--root", "s3://bkt/data/"])
    assert [m for m in capture_logs if "--root отличается" in m] == []
    client.sync_project_images_to_folders.assert_called_once()


def test_s3_sync_into_folders_passes_the_ignored_prefix_and_fails_on_failed_objects(
    tmp_path: Path, isolated_config_path: Path
) -> None:
    _folders_config(isolated_config_path, tmp_path, cache={"projects": {"proj": {"ignored_prefix": "raw"}}})
    client = _folders_client()
    client.sync_project_images_to_folders.return_value = DownloadStats(downloaded=1, failed=2, total=3)
    with patch_cli_client(client), pytest.raises(SystemExit) as caught:
        CliApp().run(["s3-sync", "--project", "proj"])
    assert client.sync_project_images_to_folders.call_args.kwargs["ignored_prefix"] == "raw"
    assert "2 из 3" in str(caught.value.code)
    assert "s3://bkt/data" in str(caught.value.code)


def test_s3_sync_without_folders_is_unchanged(tmp_path: Path, isolated_config_path: Path) -> None:
    write_split_config_yaml(
        isolated_config_path,
        project_ids={"proj": 1},
        cvat={"username": "u", "password": "p"},
        image_cache={"proj": str(tmp_path / "img")},
    )
    client = _folders_client()
    client.sync_project_images.return_value = DownloadStats(downloaded=1, total=1)
    with patch_cli_client(client):
        CliApp().run(["s3-sync", "--project", "proj"])
    client.sync_project_images_to_folders.assert_not_called()
    client.sync_project_images.assert_called_once()
    assert client.sync_project_images.call_args.args == (1, tmp_path / "img")
