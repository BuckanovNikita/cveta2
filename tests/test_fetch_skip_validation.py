"""Project promotion contracts over stateful CVAT and real task caches."""

import os
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, override
from unittest.mock import patch

import pandas as pd
import pytest
from botocore.exceptions import ClientError, ProfileNotFound

import cveta2
from cveta2.adapters.execution.concurrency import configure_workers
from cveta2.adapters.files.cache_folders import SharedCacheFolders
from cveta2.adapters.s3.task_cache import (
    S3CacheBackend,
    TaskAnnotationCache,
    get_task_cache_dir,
)
from cveta2.application.ports.cache import AnnotationScope
from cveta2.application.ports.dtos import RawAnnotations, RawJob
from cveta2.application.use_cases.fetch import FetchOptions, FetchTarget
from cveta2.composition.workflows import fetch_project
from cveta2.domain.cache import CACHE_SCHEMA_VERSION
from cveta2.domain.errors import CacheFoldersUnavailableError, CvatApiError, Cveta2Error
from cveta2.domain.models import ProjectInfo
from tests.fixtures.fake_s3 import FakeS3Client
from tests.fixtures.promotion_api import TASK_UPDATED_DATE, PromotionApi
from tests.fixtures.promotion_api import promotion_job as _job
from tests.helpers import client_with_api, make_raw_shape, write_split_config_yaml

if TYPE_CHECKING:
    from cveta2.domain.partition import PartitionResult


def _run(  # noqa: PLR0913
    api: PromotionApi,
    output: Path,
    *,
    completed_only: bool = False,
    ignore_task_ids: set[int] | None = None,
    silent_task_ids: set[int] | None = None,
    use_cache: bool = False,
    config_path: Path | None = None,
    images_dir: Path | None = None,
    save_tasks: bool = False,
    raw: bool = False,
) -> "PartitionResult":
    return fetch_project(
        client_with_api(api),
        FetchTarget(1, "promotion", output),
        FetchOptions(
            skip_validation=True,
            completed_only=completed_only,
            ignore_task_ids=ignore_task_ids,
            silent_task_ids=silent_task_ids,
            use_cache=use_cache,
            config_path=config_path,
            images_dir=images_dir,
            save_tasks=save_tasks,
            raw=raw,
        ),
    )


def test_accepts_finished_annotation_and_exports_fresh_completion(
    tmp_path: Path,
) -> None:
    api = PromotionApi({11: [RawJob(101, 0, 0, "annotation", "completed")]})
    partition = fetch_project(
        client_with_api(api),
        FetchTarget(1, "promotion", tmp_path),
        FetchOptions(skip_validation=True, use_cache=False),
    )
    assert api.writes.job_updates == [(101, "acceptance", "completed")]
    assert set(partition.dataset["task_id"]) == {11}
    exported = pd.read_csv(tmp_path / "dataset.csv")
    assert set(exported["job_stage"]) == {"acceptance"}
    assert set(exported["job_state"]) == {"completed"}
    assert exported["task_completed"].all()


@pytest.mark.parametrize("completed_only", [False, True])
def test_promotes_all_eligible_jobs_and_retry_makes_no_redundant_updates(
    tmp_path: Path,
    *,
    completed_only: bool,
) -> None:
    api = PromotionApi(
        {
            11: [_job(101), _job(102)],
            12: [
                _job(201, "acceptance"),
                _job(202, job_type="ground_truth", frame=99),
                _job(203, job_type="replica", frame=100),
            ],
            13: [_job(301, "acceptance")],
        }
    )
    partition = _run(api, tmp_path, completed_only=completed_only)
    assert api.writes.job_updates == [
        (101, "acceptance", "completed"),
        (102, "acceptance", "completed"),
        (202, "acceptance", "completed"),
        (203, "acceptance", "completed"),
    ]
    assert set(partition.dataset["task_id"]) == {11, 12, 13}
    assert partition.in_progress.empty
    assert all(all(snapshot.values()) for snapshot in api.completion_at_annotations)
    assert set(partition.dataset["task_updated_date"]) == {TASK_UPDATED_DATE}
    _run(api, tmp_path, completed_only=completed_only)
    assert api.update_attempts == [101, 102, 202, 203]


@pytest.mark.parametrize(
    "disallowed",
    [
        _job(102, state="new"),
        _job(102, state="in progress"),
        _job(102, state="rejected"),
        _job(102, "validation"),
        _job(102, "validation", "in progress"),
        _job(102, "acceptance", "rejected"),
        _job(102, "unknown"),
        _job(102, state="unknown"),
        _job(102, ""),
        _job(102, state=""),
        _job(102, job_type="ground_truth", state="new", frame=99),
        _job(102, job_type="replica", state="new", frame=100),
        _job(102, "validation", job_type="ground_truth", frame=101),
    ],
)
def test_one_disallowed_job_blocks_the_whole_task(
    tmp_path: Path,
    disallowed: RawJob,
) -> None:
    api = PromotionApi({11: [_job(101), disallowed]})
    partition = _run(api, tmp_path)
    assert api.update_attempts == []
    assert partition.dataset.empty
    assert set(partition.in_progress["task_id"]) == {11}


def test_zero_jobs_never_qualifies(tmp_path: Path) -> None:
    api = PromotionApi({11: []})
    partition = _run(api, tmp_path)
    assert api.update_attempts == []
    assert partition.dataset.empty


@pytest.mark.parametrize("silent", [False, True])
def test_ignored_tasks_are_never_inspected_for_promotion(
    tmp_path: Path,
    *,
    silent: bool,
) -> None:
    api = PromotionApi({11: [_job(101)], 12: [_job(201)]})
    api.fail_job_reads = {12}
    partition = _run(api, tmp_path, ignore_task_ids={12}, silent_task_ids={12} if silent else None)
    assert api.job_reads == [11, 11]
    assert api.update_attempts == [101]
    assert set(partition.dataset["task_id"]) == {11}


def test_option_default_preserves_normal_reads_and_leaves_jobs_unchanged(
    tmp_path: Path,
) -> None:
    api = PromotionApi({11: [_job(101)]})
    partition = fetch_project(
        client_with_api(api),
        FetchTarget(1, "promotion", tmp_path),
        FetchOptions(use_cache=False),
    )
    assert api.update_attempts == []
    assert api.job_reads == [11]
    assert api.call_counts["get_project_tasks"] == 1
    assert partition.dataset.empty
    assert set(partition.in_progress["task_id"]) == {11}


def test_public_api_promotes_by_default(tmp_path: Path) -> None:
    api = PromotionApi({11: [_job(101)]})
    partition = cveta2.fetch(
        1,
        tmp_path,
        download_images=False,
        cache="off",
        connection=cveta2.Connection(client=client_with_api(api)),
    )
    assert api.writes.job_updates == [(101, "acceptance", "completed")]
    assert set(partition.dataset["task_id"]) == {11}


def test_public_api_opt_out_leaves_jobs_unchanged(tmp_path: Path) -> None:
    api = PromotionApi({11: [_job(101)]})
    partition = cveta2.fetch(
        1,
        tmp_path,
        skip_validation=False,
        download_images=False,
        cache="off",
        connection=cveta2.Connection(client=client_with_api(api)),
    )
    assert api.update_attempts == []
    assert api.job_reads == [11]
    assert partition.dataset.empty
    assert set(partition.in_progress["task_id"]) == {11}


class ConcurrentPromotionApi(PromotionApi):
    """Block first job reads in pairs to exercise the configured worker bound."""

    def __init__(self, jobs: dict[int, list[RawJob]]) -> None:
        """Arrange pairs of overlapping promotion reads."""
        super().__init__(jobs)
        self.first_reads: set[int] = set()
        self.active = 0
        self.max_active = 0
        self.pair = threading.Barrier(2)

    @override
    def get_task_jobs(self, task_id: int) -> list[RawJob]:
        with self._lock:
            first_read = task_id not in self.first_reads
            self.first_reads.add(task_id)
            if first_read:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
        if first_read:
            try:
                self.pair.wait(timeout=3)
            finally:
                with self._lock:
                    self.active -= 1
        return super().get_task_jobs(task_id)


def test_worker_bound_and_barrier_precede_completed_only_and_annotations(
    tmp_path: Path,
) -> None:
    api = ConcurrentPromotionApi({task_id: [_job(task_id * 10)] for task_id in [11, 12, 13, 14]})
    configure_workers(s3=1, cvat=2)
    partition = _run(api, tmp_path, completed_only=True)
    assert api.max_active == 2
    assert set(partition.dataset["task_id"]) == {11, 12, 13, 14}
    assert len(api.completion_at_annotations) == 4
    assert all(all(snapshot.values()) for snapshot in api.completion_at_annotations)


def test_concurrent_failure_waits_for_in_flight_promotion_and_never_fetches(
    tmp_path: Path,
) -> None:
    api = PromotionApi({11: [_job(101)], 12: [_job(201)]})
    api.fail_updates = {101}
    second_started = threading.Event()
    first_failed = threading.Event()

    def before_update(job_id: int) -> None:
        if job_id == 101:
            assert second_started.wait(timeout=3)
            first_failed.set()
        else:
            second_started.set()
            assert first_failed.wait(timeout=3)

    api.before_update = before_update
    configure_workers(s3=1, cvat=2)
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path)
    assert "11" in str(caught.value)
    assert "101" in str(caught.value)
    assert api.writes.job_updates == [(201, "acceptance", "completed")]
    assert api.annotation_calls == []
    assert list(tmp_path.iterdir()) == []


def test_promotion_read_failure_aborts_with_context_before_annotations(
    tmp_path: Path,
) -> None:
    api = PromotionApi({11: [_job(101)]})
    api.fail_project_reads = True
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path)
    message = str(caught.value)
    assert "promotion" in message or "1" in message
    assert api.annotation_calls == []
    assert api.update_attempts == []
    assert list(tmp_path.iterdir()) == []


def test_failed_job_read_warns_and_leaves_the_task_to_the_fetch(tmp_path: Path, capture_logs: list[str]) -> None:
    api = PromotionApi({11: [_job(101)], 12: [_job(201)]})
    api.fail_job_reads_once = {11: 500}
    partition = _run(api, tmp_path)
    assert api.update_attempts == [201]
    assert set(partition.in_progress["task_id"]) == {11}
    assert set(partition.dataset["task_id"]) == {12}
    assert [m for m in capture_logs if "jobs задачи 11" in m and "не принята" in m]


def test_rate_limited_job_read_stops_with_the_rate_limit_advice(tmp_path: Path) -> None:
    api = PromotionApi({11: [_job(101)]})
    api.fail_job_reads_once = {11: 429}
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path)
    assert "CVETA2_CVAT_WORKERS" in str(caught.value)
    assert "--no-skip-validation" not in str(caught.value)
    assert api.update_attempts == []
    assert api.annotation_calls == []


def test_failed_job_update_names_the_opt_out(tmp_path: Path) -> None:
    api = PromotionApi({11: [_job(101)]})
    api.fail_updates = {101}
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path)
    assert "--no-skip-validation" in str(caught.value)
    assert "skip_validation=False" in str(caught.value)


def test_rate_limited_job_update_keeps_the_rate_limit_advice(tmp_path: Path, capture_info_logs: list[str]) -> None:
    api = PromotionApi({11: [_job(101), _job(102)]})
    api.fail_updates, api.update_failure_status = {102}, 429
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path)
    assert "CVETA2_CVAT_WORKERS" in str(caught.value)
    assert "остаются на stage acceptance" in str(caught.value)
    assert "--no-skip-validation" not in str(caught.value)
    assert api.writes.job_updates == [(101, "acceptance", "completed")]
    # The job that moved is in the log although its task failed halfway; the one that did not is absent.
    assert [m for m in capture_info_logs if "Задача 11: job 101" in m]
    assert not [m for m in capture_info_logs if "Задача 11: job 102" in m]


def test_failed_cache_open_names_the_opt_out_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    api = PromotionApi({11: [_job(101)]})

    def refused(*_args: object, **_kwargs: object) -> None:
        raise CvatApiError("storage denied", status_code=403)

    monkeypatch.setattr("cveta2.composition.client.CvatClient.detect_project_cloud_storage", refused)
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path / "output", use_cache=True)
    assert "кэш аннотаций проекта 1" in str(caught.value)
    assert "--no-skip-validation" in str(caught.value)
    assert api.update_attempts == []
    assert api.annotation_calls == []


def test_each_promoted_job_is_logged(tmp_path: Path, capture_info_logs: list[str]) -> None:
    api = PromotionApi({11: [_job(101), _job(102)]})
    _run(api, tmp_path)
    assert [m for m in capture_info_logs if "Задача 11: job 101" in m]
    assert [m for m in capture_info_logs if "Задача 11: job 102" in m]


def test_partial_update_failure_preserves_changes_aborts_outputs_and_can_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = PromotionApi({11: [_job(101), _job(102)]})
    api.fail_updates = {102}
    output = tmp_path / "output"
    output.mkdir()
    previous = output / "dataset.csv"
    previous.write_text("previous export", encoding="utf-8")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("failed promotion must not download")

    monkeypatch.setattr("cveta2.composition.client.CvatClient.download_images", forbidden)
    with pytest.raises(Cveta2Error) as caught:
        _run(
            api,
            output,
            images_dir=tmp_path / "images",
            save_tasks=True,
            raw=True,
        )
    assert "11" in str(caught.value)
    assert "102" in str(caught.value)
    assert api.writes.job_updates == [(101, "acceptance", "completed")]
    assert api.annotation_calls == []
    assert previous.read_text(encoding="utf-8") == "previous export"
    assert [path.name for path in output.iterdir()] == ["dataset.csv"]
    assert not (tmp_path / "images").exists()
    api.fail_updates.clear()
    partition = _run(api, output)
    assert api.update_attempts == [101, 102, 102]
    assert set(partition.dataset["task_id"]) == {11}


_STALE_SHAPE_ID = 4242
_LEGACY_KEY = "cache-bucket/custom-cache/task_annotations/task_11.json"


def _seed_stale_cache(api: PromotionApi, root: Path, s3: FakeS3Client | None = None) -> tuple[Path, str]:
    cache_dir = get_task_cache_dir(1, root=root)
    backend = S3CacheBackend(s3, "cache-bucket", "custom-cache", explicit_location=True) if s3 is not None else None
    cache = TaskAnnotationCache(cache_dir, s3=backend)
    task = api.get_project_tasks(1)[0]
    stale = RawAnnotations(shapes=[make_raw_shape(id=_STALE_SHAPE_ID, frame=0)])
    cache.put(task, AnnotationScope(jobs=tuple(api.jobs[11]), whole_task=True), stale)
    if s3 is not None:
        s3.delete_calls.clear()  # the seeding write dropped the old-format object; assert the run's deletes only
    return (
        cache_dir / "task_11" / "task.json",
        "cache-bucket/custom-cache/task_annotations/task_11/task.json",
    )


def _custom_config(tmp_path: Path, project: ProjectInfo) -> tuple[Path, Path]:
    root = get_task_cache_dir(project.id).parent
    config = write_split_config_yaml(
        tmp_path / "fetch-config.yaml",
        project_ids={project.name: project.id},
        cache={
            "projects": {
                "promotion": {
                    "task_cache_s3": "s3://cache-bucket/custom-cache",
                }
            },
        },
    )
    return config, root


def test_promotion_invalidates_custom_local_and_s3_caches_before_first_patch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    api = PromotionApi({11: [_job(101), _job(102)]})
    config, root = _custom_config(tmp_path, api.get_project(1))
    s3 = FakeS3Client()
    stale_path, stale_key = _seed_stale_cache(api, root, s3)
    unrelated = root / "project_1" / "task_999.json"
    unrelated.write_text("other task", encoding="utf-8")
    s3.objects["other-bucket/other-key"] = b"unrelated"
    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", lambda _endpoint: s3)

    def before_update(_job_id: int) -> None:
        assert not stale_path.exists()
        assert stale_key not in s3.objects
        assert unrelated.read_text(encoding="utf-8") == "other task"
        assert s3.objects["other-bucket/other-key"] == b"unrelated"

    api.before_update = before_update
    partition = _run(api, tmp_path / "output", use_cache=True, config_path=config)
    # The barrier deletes before the first PATCH; the later fetch write may drop the old object again.
    assert s3.delete_calls[:2] == [stale_key, _LEGACY_KEY]
    assert set(s3.delete_calls) == {stale_key, _LEGACY_KEY}
    assert api.annotation_calls == [11]
    assert set(partition.dataset["image_name"]) == {"11.jpg"}
    assert set(partition.dataset["job_stage"]) == {"acceptance"}
    assert partition.dataset["task_completed"].all()
    assert f'"id":{_STALE_SHAPE_ID}'.encode() not in stale_path.read_bytes()


@pytest.mark.parametrize("disabled_by", ["option", "environment"])
def test_disabled_cache_still_invalidates_local_without_contacting_s3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    disabled_by: str,
) -> None:
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "true" if disabled_by == "environment" else "false")
    api = PromotionApi({11: [_job(101)]})
    config, root = _custom_config(tmp_path, api.get_project(1))
    stale_path, _key = _seed_stale_cache(api, root)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("cache-disabled promotion must not contact S3")

    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", forbidden)
    monkeypatch.setattr("cveta2.composition.client.CvatClient.detect_project_cloud_storage", forbidden)

    def before_update(_job_id: int) -> None:
        assert not stale_path.exists()

    api.before_update = before_update
    partition = _run(api, tmp_path / "output", config_path=config, use_cache=disabled_by != "option")
    assert not stale_path.exists()
    assert set(partition.dataset["image_name"]) == {"11.jpg"}


def test_partial_mutation_failure_leaves_both_cache_layers_invalidated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    api = PromotionApi({11: [_job(101), _job(102)]})
    api.fail_updates = {102}
    config, root = _custom_config(tmp_path, api.get_project(1))
    s3 = FakeS3Client()
    stale_path, stale_key = _seed_stale_cache(api, root, s3)
    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", lambda _endpoint: s3)
    with pytest.raises(Cveta2Error):
        _run(api, tmp_path / "output", use_cache=True, config_path=config)
    assert not stale_path.exists()
    assert stale_key not in s3.objects
    assert s3.delete_calls == [stale_key, _LEGACY_KEY]
    assert api.annotation_calls == []
    api.fail_updates.clear()
    partition = _run(api, tmp_path / "output", use_cache=True, config_path=config)
    assert api.update_attempts == [101, 102, 102]
    assert set(partition.dataset["image_name"]) == {"11.jpg"}


class FailingDeleteS3(FakeS3Client):
    @override
    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.delete_calls.append(self._store_key(Bucket, Key))
        raise ClientError({"Error": {"Code": "AccessDenied"}}, "DeleteObject")


@pytest.mark.parametrize(
    ("layer", "use_cache"),
    [("local", True), ("s3", True), ("local", False)],
    ids=["local", "s3", "local-with-cache-disabled"],
)
def test_invalidation_failure_aborts_before_task_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    layer: str,
    *,
    use_cache: bool,
) -> None:
    """Promotion needs strict invalidation even when cache reads are disabled."""
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    api = PromotionApi({11: [_job(101)]})
    config, root = _custom_config(tmp_path, api.get_project(1))
    s3 = FailingDeleteS3() if layer == "s3" else FakeS3Client()
    stale_path, _key = _seed_stale_cache(api, root, s3)
    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", lambda _endpoint: s3)
    if layer == "local":
        original_rmtree = shutil.rmtree

        def deny_stale_rmtree(path: Path) -> None:
            if Path(path) == stale_path.parent:
                raise PermissionError("cache deletion denied")
            original_rmtree(path)

        monkeypatch.setattr("cveta2.adapters.s3.task_cache.shutil.rmtree", deny_stale_rmtree)
    with pytest.raises(Cveta2Error) as caught:
        _run(api, tmp_path / "output", use_cache=use_cache, config_path=config)
    assert "кэш задачи 11" in str(caught.value)
    assert "--no-skip-validation" in str(caught.value)
    assert api.update_attempts == []
    assert api.annotation_calls == []
    assert not (tmp_path / "output").exists()


def test_promotion_without_an_s3_client_aborts_before_task_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The barrier cannot prove the mirror is clear, so it must not write."""
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    api = PromotionApi({11: [_job(101)]})
    config, _root = _custom_config(tmp_path, api.get_project(1))

    def missing_profile(_endpoint: str | None) -> None:
        raise ProfileNotFound(profile="absent")

    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", missing_profile)
    with pytest.raises(Cveta2Error, match="кэш задачи 11") as caught:
        _run(api, tmp_path / "output", use_cache=True, config_path=config)
    assert "--no-skip-validation" in str(caught.value)
    assert api.update_attempts == []
    assert api.annotation_calls == []


_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")


def _shared_folders(tmp_path: Path, config_path: Path, *, create: bool = True) -> tuple[Path, Path]:
    """List two shared cache folders in the global file of the promotion project."""
    a, b = tmp_path / "a", tmp_path / "b"
    if create:
        a.mkdir()
        b.mkdir()
    write_split_config_yaml(
        config_path, project_ids={"promotion": 1}, global_sections={"cache_folders": [str(a), str(b)]}
    )
    return a, b


def _folder_entry_dir(root: Path) -> Path:
    return root / f"task_annotations/v{CACHE_SCHEMA_VERSION}/project_1/task_11"


def test_skip_validation_with_no_cache_still_clears_every_folder(tmp_path: Path, isolated_config_path: Path) -> None:
    a, b = _shared_folders(tmp_path, isolated_config_path)
    for root in (a, b):
        _folder_entry_dir(root).mkdir(parents=True)
        (_folder_entry_dir(root) / "job_101.json").write_bytes(b"{}")
    api = PromotionApi({11: [_job(101)]})

    _run(api, tmp_path / "out", use_cache=False)

    assert not _folder_entry_dir(a).exists()
    assert not _folder_entry_dir(b).exists()
    assert api.writes.job_updates == [(101, "acceptance", "completed")]


def test_skip_validation_stops_before_the_first_cvat_write_when_no_folder_is_readable(
    tmp_path: Path, isolated_config_path: Path
) -> None:
    _shared_folders(tmp_path, isolated_config_path, create=False)
    api = PromotionApi({11: [_job(101)]})

    with pytest.raises(CacheFoldersUnavailableError) as caught:
        _run(api, tmp_path / "out")

    assert api.writes.job_updates == []
    assert api.call_counts["get_project_tasks"] == 1
    assert "--no-skip-validation" not in str(caught.value)
    assert not (tmp_path / "out").exists()


def test_nothing_to_promote_never_checks_unreadable_folders(tmp_path: Path, isolated_config_path: Path) -> None:
    _shared_folders(tmp_path, isolated_config_path, create=False)
    api = PromotionApi({11: [_job(101, "acceptance")], 12: [_job(201, state="in progress")]})
    _run(api, tmp_path / "out")  # use_cache=False, no images: the fetch itself needs no folder
    assert api.update_attempts == []
    assert (tmp_path / "out" / "dataset.csv").exists()


def test_nothing_to_promote_prints_no_stale_entries_advice(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
) -> None:
    _shared_folders(tmp_path, isolated_config_path, create=False)
    api = PromotionApi({11: [_job(101, "acceptance")]})
    _run(api, tmp_path / "out")
    assert [m for m in capture_logs if "Общий каталог кэша" in m]
    assert not [m for m in capture_logs if "fetch --force" in m]


@pytest.mark.parametrize("jobs", [{}, {11: [_job(101)]}])
def test_no_task_left_after_the_ignore_list_changes_nothing(
    tmp_path: Path, isolated_config_path: Path, jobs: dict[int, list[RawJob]]
) -> None:
    _shared_folders(tmp_path, isolated_config_path, create=False)
    api = PromotionApi(jobs)
    _run(api, tmp_path / "out", ignore_task_ids=set(jobs), silent_task_ids=set(jobs))
    assert api.job_reads == []
    assert api.update_attempts == []


def test_a_failed_folder_check_is_made_once_for_all_workers(tmp_path: Path, isolated_config_path: Path) -> None:
    _shared_folders(tmp_path, isolated_config_path, create=False)
    api = ConcurrentPromotionApi({11: [_job(101)], 12: [_job(201)]})  # both first reads overlap
    configure_workers(s3=1, cvat=2)
    with (
        patch.object(SharedCacheFolders, "require", autospec=True, side_effect=SharedCacheFolders.require) as require,
        pytest.raises(CacheFoldersUnavailableError),
    ):
        _run(api, tmp_path / "out")
    assert require.call_count == 1
    assert sorted(api.job_reads) == [11, 12]  # both workers read their jobs before the one shared check
    assert api.writes.job_updates == []


@_SKIP_ROOT
def test_skip_validation_with_read_only_folders_warns_stale_and_continues(
    tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    a, b = _shared_folders(tmp_path, isolated_config_path)
    a.chmod(0o555)
    b.chmod(0o555)
    api = PromotionApi({11: [_job(101)]})
    monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
    monkeypatch.setattr("cveta2.adapters.s3.task_cache.make_s3_client", lambda _endpoint: FakeS3Client())

    _run(api, tmp_path / "out", use_cache=True, config_path=isolated_config_path)

    assert len([m for m in capture_logs if "fetch --force" in m]) == 2
    assert len([m for m in capture_logs if "Ни один общий каталог кэша не доступен для записи" in m]) == 1
    assert api.writes.job_updates == [(101, "acceptance", "completed")]
