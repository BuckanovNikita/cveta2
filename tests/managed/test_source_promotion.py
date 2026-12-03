"""The managed source adapter promotes completed annotation before the inventory of a CVAT project."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.files.cache_folders import SharedCacheFolders
from cveta2.composition.client import CvatClient
from cveta2.composition.managed_sources import ManagedSources, open_sources
from cveta2.domain.cache import CACHE_SCHEMA_VERSION
from cveta2.domain.errors import CacheFoldersUnavailableError, Cveta2Error
from cveta2.domain.managed.metadata import CvatProjectSource
from cveta2.domain.managed.snapshot import ObservedProject
from tests.fixtures.promotion_api import PromotionApi, promotion_job

SOURCE = CvatProjectSource(type="cvat-project", project_id=1)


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


def test_one_folder_set_serves_promotion_and_inventory(tmp_path: Path) -> None:
    opened = Mock(return_value=SharedCacheFolders([tmp_path]))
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
