"""The managed source adapter promotes completed annotation before the inventory of a CVAT project."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import override
from unittest.mock import Mock, patch

import pytest

from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.execution.concurrency import configure_workers, run_concurrent
from cveta2.adapters.execution.progress import ProgressEvent, observe_progress
from cveta2.adapters.files.cache_folders import SharedCacheFolders
from cveta2.application.ports.dtos import RawJob
from cveta2.composition.client import CvatClient
from cveta2.composition.managed_sources import ManagedSources, open_sources
from cveta2.domain.cache import CACHE_SCHEMA_VERSION
from cveta2.domain.errors import CacheFoldersUnavailableError, Cveta2Error
from cveta2.domain.managed.metadata import CvatProjectSource
from cveta2.domain.managed.snapshot import ObservedProject
from cveta2.domain.models import ProjectInfo, TaskInfo
from cveta2.domain.storage import CloudStorageInfo
from tests.fixtures.fake_s3 import FakeS3Client
from tests.fixtures.promotion_api import PromotionApi, promotion_job
from tests.helpers import write_split_config_yaml

SOURCE = CvatProjectSource(type="cvat-project", project_id=1)
SECOND = CvatProjectSource(type="cvat-project", project_id=2)


def _entry(root: Path, project_id: int, task_id: int) -> Path:
    """Seed a task's entry in the shared folder *root* and return its directory."""
    entry_dir = root / f"task_annotations/v{CACHE_SCHEMA_VERSION}/project_{project_id}/task_{task_id}"
    entry_dir.mkdir(parents=True)
    (entry_dir / "job_1.json").write_bytes(b"{}")
    return entry_dir


class TwoProjectApi(PromotionApi):
    """Project 2, named ``second``, owns task 21; project 1 owns the other tasks."""

    def __init__(self, jobs: dict[int, list[RawJob]]) -> None:
        """Serve the second project beside the first."""
        super().__init__(jobs)
        self.other_projects = [ProjectInfo(id=2, name="second")]

    @override
    def get_project_tasks(self, project_id: int) -> list[TaskInfo]:
        if project_id not in {1, 2}:
            return []
        return [task for task in super().get_project_tasks(1) if (task.id == 21) == (project_id == 2)]


@contextmanager
def _sources(api: PromotionApi) -> Iterator[ManagedSources]:
    """Open the real managed sources over a CVAT client bound to the fake API."""
    client = CvatClient(CvatConfig(host="https://cvat.example"), api=api)
    with patch("cveta2.composition.managed_sources.CvatClient", return_value=client), open_sources() as sources:
        yield sources


def test_promotion_is_observed_by_the_inventory_and_the_read() -> None:
    api = PromotionApi({11: [promotion_job(101)], 12: [promotion_job(201, state="in progress")]})
    with _sources(api) as sources:
        sources.promote_completed([SOURCE])
        project = sources.inspect(SOURCE)
        assert isinstance(project, ObservedProject)
        tasks = {task.task_id: task for task in project.tasks}
        assert tasks[11].regular_job_statuses == {101: ("acceptance", "completed")}
        assert tasks[11].status == "completed"
        assert tasks[11].eligible
        assert tasks[12].regular_job_statuses == {201: ("annotation", "in progress")}
        _, rows = sources.read(project, 11)  # no "changed during fetch"
        assert set(rows["task_id"]) == {11}
    assert api.writes.job_updates == [(101, "acceptance", "completed")]


def test_ignored_tasks_are_not_promoted() -> None:
    api = PromotionApi({11: [promotion_job(101)], 12: [promotion_job(201)]})
    with (
        patch("cveta2.composition.managed_sources.load_ignore_sets", return_value=({11}, None)),
        _sources(api) as sources,
    ):
        sources.promote_completed([SOURCE])
    assert api.update_attempts == [201]  # the other task proves promotion ran
    assert api.job_reads == [12]


def test_every_project_is_resolved_before_the_first_change() -> None:
    api = PromotionApi({11: [promotion_job(101)]})  # project 1 has a task to promote
    missing = CvatProjectSource(type="cvat-project", project_id=999)
    with _sources(api) as sources, pytest.raises(Cveta2Error):
        sources.promote_completed([SOURCE, missing])
    assert api.update_attempts == []
    assert api.job_reads == []


def test_a_failed_job_read_stops_a_managed_run() -> None:
    api = PromotionApi({11: [promotion_job(101)], 12: [promotion_job(201)]})
    api.fail_job_reads = {11}  # tasks go in ID order with one worker: 11 fails before 12 is looked at
    with _sources(api) as sources, pytest.raises(Cveta2Error, match="jobs задачи 11"):
        sources.promote_completed([SOURCE])
    assert api.update_attempts == []


def test_unreadable_folders_stop_only_when_a_task_has_jobs_to_promote(tmp_path: Path) -> None:
    def folders() -> SharedCacheFolders:
        return SharedCacheFolders([tmp_path / "missing"])

    nothing_to_promote = PromotionApi({11: [promotion_job(101, "acceptance")]})
    with (
        patch("cveta2.composition.managed_sources.open_cache_folders", side_effect=folders),
        _sources(nothing_to_promote) as sources,
    ):
        sources.promote_completed([SOURCE])
    assert nothing_to_promote.job_reads == [11]
    assert nothing_to_promote.update_attempts == []

    ready = PromotionApi({11: [promotion_job(101)]})
    with (
        patch("cveta2.composition.managed_sources.open_cache_folders", side_effect=folders),
        _sources(ready) as sources,
        pytest.raises(CacheFoldersUnavailableError),
    ):
        sources.promote_completed([SOURCE])
    assert ready.update_attempts == []


def test_disabled_cache_still_clears_folder_entries_and_skips_s3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry_dir = tmp_path / f"task_annotations/v{CACHE_SCHEMA_VERSION}/project_1/task_11"
    entry_dir.mkdir(parents=True)
    (entry_dir / "job_101.json").write_bytes(b"{}")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("cache-disabled promotion must not contact S3")

    # A disabled cache must not ask CVAT for the S3 mirror.
    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", forbidden)
    monkeypatch.setattr("cveta2.composition.client.CvatClient.detect_project_cloud_storage", forbidden)
    api = PromotionApi({11: [promotion_job(101)]})
    seen: list[bool] = []
    api.before_update = lambda _job_id: seen.append(entry_dir.exists())  # cleared before the first job change
    with (
        patch("cveta2.composition.managed_sources.open_cache_folders", return_value=SharedCacheFolders([tmp_path])),
        patch("cveta2.composition.managed_sources.is_cache_disabled", return_value=True),
        _sources(api) as sources,
    ):
        sources.promote_completed([SOURCE])
    assert seen == [False]
    assert api.writes.job_updates == [(101, "acceptance", "completed")]


@pytest.mark.parametrize("shared", [True, False])
def test_one_folder_set_serves_promotion_and_inventory(tmp_path: Path, *, shared: bool) -> None:
    # Without shared folders the caches fall back to XDG_CACHE_HOME, which conftest points into tmp_path.
    opened = Mock(return_value=SharedCacheFolders([tmp_path]) if shared else None)
    api = PromotionApi({11: [promotion_job(101)]})  # a task to promote: promotion needs the folder set first
    with (
        patch("cveta2.composition.managed_sources.open_cache_folders", opened),
        patch("cveta2.composition.managed_sources.is_cache_disabled", return_value=False),
        _sources(api) as sources,
    ):
        sources.promote_completed([SOURCE])
        sources.inspect(SOURCE)
    assert opened.call_count == 1
    assert api.writes.job_updates == [(101, "acceptance", "completed")]


def test_enabled_cache_clears_the_folder_entry_and_the_s3_mirror_before_the_first_job_change(
    tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    # A bare prefix keeps the bucket of the project storage, so the mirror needs both the storage and the setting.
    write_split_config_yaml(
        isolated_config_path,
        project_ids={"promotion": 1},
        cache={"projects": {"promotion": {"task_cache_s3": "custom-cache"}}},
    )
    entry_dir = _entry(tmp_path / "shared", 1, 11)
    stale_key = "cache-bucket/custom-cache/task_annotations/task_11/job_101.json"
    s3 = FakeS3Client({stale_key: b"{}"})
    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", lambda _endpoint: s3)
    storage = CloudStorageInfo(id=5, bucket="cache-bucket", prefix="images", endpoint_url="")
    api = PromotionApi({11: [promotion_job(101)]}, cloud_storage=storage)
    seen: list[tuple[bool, bool]] = []
    api.before_update = lambda _job_id: seen.append((entry_dir.exists(), stale_key in s3.objects))
    with (
        patch(
            "cveta2.composition.managed_sources.open_cache_folders",
            return_value=SharedCacheFolders([tmp_path / "shared"]),
        ),
        _sources(api) as sources,
    ):
        sources.promote_completed([SOURCE])
    assert seen == [(False, False)]
    assert api.writes.job_updates == [(101, "acceptance", "completed")]


def test_one_cvat_client_serves_promotion_inventory_and_read() -> None:
    api = PromotionApi({11: [promotion_job(101)]})
    client = CvatClient(CvatConfig(host="https://cvat.example"), api=api)
    with patch("cveta2.composition.managed_sources.CvatClient", return_value=client) as made, open_sources() as sources:
        sources.promote_completed([SOURCE])
        project = sources.inspect(SOURCE)
        sources.read(project, 11)
    assert made.call_count == 1


def test_promotion_reports_its_phase_per_project() -> None:
    api = PromotionApi({11: [promotion_job(101)]})
    events: list[tuple[str, str]] = []

    def record(event: ProgressEvent) -> None:
        events.append((event.stage, event.status))

    with _sources(api) as sources, observe_progress(record):
        sources.promote_completed([SOURCE])
    assert ("Принятие готовой разметки проекта 1", "finished") in events


def test_each_project_is_promoted_in_declared_order_with_its_own_cache(tmp_path: Path) -> None:
    first = _entry(tmp_path, 1, 11)
    second = _entry(tmp_path, 2, 21)
    api = TwoProjectApi({11: [promotion_job(101)], 21: [promotion_job(201)]})
    seen: list[tuple[int, bool, bool]] = []
    api.before_update = lambda job_id: seen.append((job_id, first.exists(), second.exists()))
    opened = Mock(return_value=SharedCacheFolders([tmp_path]))
    with patch("cveta2.composition.managed_sources.open_cache_folders", opened), _sources(api) as sources:
        sources.promote_completed([SECOND, SOURCE])
    # Project 2 goes first: only its entry is gone at its job change, and project 1's at the next.
    assert seen == [(201, True, False), (101, False, False)]
    assert api.writes.job_updates == [(201, "acceptance", "completed"), (101, "acceptance", "completed")]
    assert opened.call_count == 1


def test_promotion_runs_one_task_at_a_time_whatever_an_earlier_call_configured() -> None:
    configure_workers(s3=1, cvat=4)  # what any connection opened earlier in the same Python process leaves behind
    api = PromotionApi({11: [promotion_job(101)], 12: [promotion_job(201)]})
    with (
        patch("cveta2.composition.managed_sources.run_concurrent", wraps=run_concurrent) as runner,
        _sources(api) as sources,
    ):
        sources.promote_completed([SOURCE])
    assert runner.call_args.kwargs["max_workers"] == 1
    assert api.update_attempts == [101, 201]
