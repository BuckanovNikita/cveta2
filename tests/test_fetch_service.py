"""Canonical fetch-service/client scenarios over FakeCvatApi + CvatClient.

Owns the coco8 fixture scenarios (normal, all-empty, all-removed,
frames-1-2-removed, zero-frame-empty-last-removed) exercised end-to-end
through the fetch service and :class:`CvatClient`.
"""

from __future__ import annotations

import errno
import os
import shutil
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import TYPE_CHECKING
from unittest.mock import patch

import pandas as pd
import pytest
import yaml

import cveta2
from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.execution.concurrency import configure_workers
from cveta2.adapters.files.dataset import read_dataset_csv
from cveta2.adapters.s3.download import ImageDownloader
from cveta2.adapters.s3.task_cache import TaskAnnotationCache
from cveta2.application.client.job_cache import CachedAnnotations
from cveta2.application.ports.dtos import (
    RawAnnotations,
    RawDataMeta,
    RawFrame,
    RawJob,
)
from cveta2.application.use_cases.fetch import (
    FetchDependencies,
    FetchOptions,
    FetchTarget,
    _FetchStats,
    _retrieve_task,
)
from cveta2.composition.client import CvatClient
from cveta2.composition.workflows import fetch_dependencies, fetch_project, fetch_selected_tasks
from cveta2.domain.cache_folders import encode_cache_component
from cveta2.domain.errors import CacheFoldersUnavailableError, CvatApiError, Cveta2Error
from cveta2.domain.models import (
    CSV_COLUMNS,
    BBoxAnnotation,
    DeletedImage,
    ProjectInfo,
    TaskInfo,
)
from cveta2.domain.partition import (
    PartitionResult,
    completed_task_ids,
    partition_annotations_df,
)
from cveta2.domain.verification.cells import is_missing
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.fixtures.fake_cvat_project import LoadedFixtures
from tests.fixtures.fake_s3 import FakeS3Client
from tests.helpers import (
    build_fake,
    fetch_all_annotations,
    make_cs_info,
    make_fake_client,
    make_raw_shape,
    make_task,
    output_tree,
    split_records,
    write_split_config_yaml,
)

if TYPE_CHECKING:
    from cveta2.application.ports.cache_folders import CacheFolders
    from cveta2.composition.client import FetchContext
    from cveta2.domain.models import ProjectAnnotations
    from cveta2.domain.storage import CloudStorageInfo, DownloadStats

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_IMAGE_NAMES = [
    "000000000009.jpg",
    "000000000025.jpg",
    "000000000030.jpg",
    "000000000034.jpg",
    "000000000036.jpg",
    "000000000042.jpg",
    "000000000049.jpg",
    "000000000061.jpg",
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        # (box count, annotated frames, frames without boxes, deleted frames)
        ("normal", (30, set(range(8)), set(), set())),
        ("all-empty", (0, set(), set(range(8)), set())),
        # Shapes on deleted frames are still extracted.
        ("all-removed", (30, set(range(8)), set(), set(range(8)))),
        ("frames-1-2-removed", (30, set(range(8)), set(), {1, 2})),
        ("zero-frame-empty-last-removed", (17, set(range(1, 7)), {0}, {7})),
    ],
)
def test_single_task_scenario_records(
    coco8_fixtures: LoadedFixtures,
    scenario: str,
    expected: tuple[int, set[int], set[int], set[int]],
) -> None:
    """Each coco8 scenario yields its boxes, empty frames and deletions."""
    bbox_count, annotated, without, deleted = expected
    fake = build_fake(coco8_fixtures, [scenario], statuses=["completed"])
    result = fetch_all_annotations(make_fake_client(fake), fake.project.id)

    bbox_records, without_records = split_records(result)
    assert len(bbox_records) == bbox_count
    assert {a.frame_id for a in bbox_records} == annotated
    assert {w.frame_id for w in without_records} == without
    assert len(without_records) == len(without)
    assert {d.frame_id for d in result.deleted_images} == deleted
    assert len(result.deleted_images) == len(deleted)
    for record in [*result.annotations, *result.deleted_images]:
        assert record.image_name == _IMAGE_NAMES[record.frame_id]


def test_mixed_tasks_aggregation(coco8_fixtures: LoadedFixtures) -> None:
    """Three tasks aggregated: normal + all-empty + all-removed."""
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-empty", "all-removed"],
        statuses=["completed", "completed", "completed"],
    )
    result = fetch_all_annotations(make_fake_client(fake), fake.project.id)

    bbox_records, without_records = split_records(result)
    assert len(bbox_records) == 60  # 30 + 0 + 30
    assert len(result.deleted_images) == 8  # only from all-removed
    assert len(without_records) == 8  # only from all-empty


def test_completed_only_filter(coco8_fixtures: LoadedFixtures) -> None:
    """completed_only=True skips non-completed tasks."""
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-empty"],
        statuses=["completed", "annotation"],
    )
    result = fetch_all_annotations(make_fake_client(fake), fake.project.id, completed_only=True)

    # Only the "normal" (completed) task processed; "all-empty" skipped entirely
    bbox_records, without_records = split_records(result)
    assert len(bbox_records) == 30
    # All 8 frames accounted for across annotations + without_annotations
    annotated_frames = {a.frame_id for a in bbox_records}
    without_frames = {w.frame_id for w in without_records}
    assert annotated_frames | without_frames == set(range(8))


def test_csv_rows_structure(normal_fake: LoadedFixtures) -> None:
    """to_csv_rows() output has all CSV_COLUMNS keys."""
    fake = normal_fake
    result = fetch_all_annotations(make_fake_client(fake), fake.project.id)

    rows = result.to_csv_rows()
    assert len(rows) > 0

    expected_keys = set(CSV_COLUMNS)
    for row in rows:
        assert set(row.keys()) == expected_keys
        assert isinstance(row["attributes"], str)


def test_fetch_to_partition_restore_and_three_way(
    coco8_fixtures: LoadedFixtures,
) -> None:
    """Fetch feeds partition: restore wins, non-completed -> in_progress.

    Combines three pipeline behaviours end-to-end:
    - a frame deleted in an earlier completed task but re-annotated in a
      later one is NOT reported deleted (restore wins).  ``build_fake``
      numbers the tasks ascending in the order named below, so
      ``all-removed`` is the earlier task and ``normal`` the later one;
    - a non-completed task fetched alongside produces ``in_progress`` rows;
    - an externally-injected completed deletion from a task id above every
      fixture task wins, sending its images to ``deleted``/``obsolete``.
    """
    fake = build_fake(
        coco8_fixtures,
        ["all-removed", "normal", "all-empty"],
        statuses=["completed", "completed", "annotation"],
    )
    result = fetch_all_annotations(make_fake_client(fake), fake.project.id)
    df = pd.DataFrame(result.to_csv_rows())

    external_delete = DeletedImage(
        task_id=999,
        task_name="external-delete",
        task_updated_date="2026-03-01T00:00:00+00:00",
        job_stage="acceptance",
        job_state="completed",
        task_completed=True,
        frame_id=0,
        image_name=_IMAGE_NAMES[0],
    )
    all_deleted = [*result.deleted_images, external_delete]
    partition = partition_annotations_df(df, all_deleted)

    # Only the external deletion survives; the earlier all-removed deletions
    # are overridden by the later normal re-annotation (restore wins).
    assert [d.image_name for d in partition.deleted_images] == [_IMAGE_NAMES[0]]
    assert _IMAGE_NAMES[0] in set(partition.obsolete["image_name"])

    # The non-completed all-empty task contributes in_progress rows.
    assert len(partition.in_progress) > 0
    assert fake.tasks[2].id in set(partition.in_progress["task_id"].unique())

    # The completed normal task feeds the dataset for its non-deleted frames.
    assert len(partition.dataset) > 0
    assert fake.tasks[1].id in set(partition.dataset["task_id"].unique())


@pytest.mark.parametrize(
    "fail_methods",
    [
        ("get_task_data_meta", "get_task_annotations"),
        # The jobs decide which partition every row lands on, so a 5xx on
        # them skips the task rather than emitting it without job positions.
        ("get_task_jobs",),
    ],
    ids=["data", "jobs"],
)
def test_a_5xx_task_is_skipped(coco8_fixtures: LoadedFixtures, fail_methods: tuple[str, ...]) -> None:
    """When one task returns 5xx, that task is skipped and others are processed."""
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-empty"],
        statuses=["completed", "completed"],
    )
    api = FakeCvatApi(fake, fail_task_ids={fake.tasks[1].id}, fail_methods=fail_methods)

    result = fetch_all_annotations(CvatClient(CvatConfig(), api=api), fake.project.id, project_name="test-project")

    bbox_records = [a for a in result.annotations if isinstance(a, BBoxAnnotation)]
    assert len(bbox_records) == 30
    assert {a.task_id for a in result.annotations} == {fake.tasks[0].id}


def test_job_position_reaches_every_record(normal_fake: LoadedFixtures) -> None:
    """Each record carries the stage/state of the job that owns its frame."""
    client = CvatClient(CvatConfig(), api=FakeCvatApi(normal_fake))

    result = fetch_all_annotations(
        client,
        normal_fake.project.id,
        project_name="test-project",
    )

    assert result.annotations
    assert {(a.job_stage, a.job_state) for a in result.annotations} == {("acceptance", "completed")}


@pytest.mark.parametrize(
    ("status", "raise_on_failure"),
    [(404, False), (500, True)],
    ids=["4xx", "5xx-with-raise-on-failure"],
)
def test_fatal_task_errors_propagate(
    coco8_fixtures: LoadedFixtures,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    *,
    raise_on_failure: bool,
) -> None:
    """A non-5xx error, or any error under CVETA2_RAISE_ON_FAILURE, is re-raised."""
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-empty"],
        statuses=["completed", "completed"],
    )
    api = FakeCvatApi(fake, fail_task_ids={fake.tasks[1].id}, fail_status=status)
    if raise_on_failure:
        monkeypatch.setenv("CVETA2_RAISE_ON_FAILURE", "true")

    with pytest.raises(CvatApiError) as exc_info:
        fetch_all_annotations(CvatClient(CvatConfig(), api=api), fake.project.id)
    assert exc_info.value.status_code == status


# ---------------------------------------------------------------------------
# resolve_project_id
# ---------------------------------------------------------------------------


def test_resolve_project_id_digit_string(normal_fake: LoadedFixtures) -> None:
    """Digit-string input returns the integer directly."""
    client = make_fake_client(normal_fake)
    assert client.resolve_project_id("42") == 42


def test_resolve_project_id_casefold_name(normal_fake: LoadedFixtures) -> None:
    """Name matching is case-insensitive."""
    fake = normal_fake
    client = make_fake_client(fake)
    name = fake.project.name
    # Use uppercased name — should still resolve
    result = client.resolve_project_id(name.upper(), cached=[fake.project])
    assert result == fake.project.id


def test_resolve_project_id_not_found(normal_fake: LoadedFixtures) -> None:
    """Non-existent project name raises ProjectNotFoundError naming the spec.

    The message is the only place the rejected spec appears; replacing it
    wholesale left the raise indistinguishable from a bare one.
    """
    from cveta2.domain.errors import ProjectNotFoundError

    client = make_fake_client(normal_fake)

    with pytest.raises(ProjectNotFoundError, match="does-not-exist"):
        client.resolve_project_id("does-not-exist")


def test_resolve_project_id_live_identity_wins_over_stale_cache() -> None:
    """A cached name must not authorize a stale project ID on an active client."""
    api = FakeCvatApi.from_tasks([], project_name="shared")
    client = CvatClient(CvatConfig(), api=api)

    resolved = client.resolve_project_id(
        "shared",
        cached=[ProjectInfo(id=99, name="shared")],
    )

    assert resolved == 1


def test_resolve_project_id_picks_the_named_project_from_the_api() -> None:
    """A second, differently named project makes the name match load-bearing."""
    api = FakeCvatApi.from_tasks(
        [],
        project_name="first",
        other_projects=[ProjectInfo(id=42, name="second")],
    )

    assert CvatClient(CvatConfig(), api=api).resolve_project_id("second") == 42


def test_count_images_unique_and_empty() -> None:
    """count_images counts unique image names; empty/columnless frames give 0."""
    from cveta2.domain.output import count_images

    df = pd.DataFrame({"image_name": ["a.jpg", "a.jpg", "b.jpg"], "instance_label": ["x", "y", "x"]})
    assert count_images(df) == 2
    assert count_images(pd.DataFrame()) == 0
    assert count_images(pd.DataFrame({"other": [1]})) == 0


def test_raw_csv_includes_deleted_images(
    coco8_fixtures: LoadedFixtures,
    tmp_path: Path,
) -> None:
    """--raw produces raw.csv containing both annotation and deletion rows."""
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-removed"],
        statuses=["completed", "completed"],
    )
    result = fetch_all_annotations(make_fake_client(fake), fake.project.id)

    from cveta2.adapters.files.dataset import write_raw_csv

    write_raw_csv(result, tmp_path / "out")

    raw_csv = tmp_path / "out" / "raw.csv"
    assert raw_csv.exists()

    raw_df = pd.read_csv(raw_csv)
    shapes = set(raw_df["instance_shape"].dropna().unique())
    assert "deleted" in shapes, "raw.csv must include deletion rows"
    assert "box" in shapes, "raw.csv must include annotation rows"

    # Total rows = annotations + deleted
    annotation_rows = result.to_csv_rows()
    expected_total = len(annotation_rows) + len(result.deleted_images)
    assert len(raw_df) == expected_total


def test_task_to_records_unknown_deleted_frame_id() -> None:
    """Deleted frame_id not in frames produces '<unknown>' image_name."""
    from cveta2.application.client.assembly import task_to_records
    from cveta2.application.ports.dtos import RawAnnotations, RawDataMeta, RawFrame

    task = TaskInfo(
        id=99,
        name="test",
        status="completed",
        subset="",
        updated_date="2026-01-01T00:00:00",
    )
    data_meta = RawDataMeta(
        frames=[RawFrame(name="a.jpg", width=640, height=480)],
        deleted_frames=[999],  # frame 999 doesn't exist
    )
    annotations = RawAnnotations(shapes=[])

    _records, deleted = task_to_records(task, data_meta, annotations, {}, {})

    assert len(deleted) == 1
    assert deleted[0].image_name == "<unknown>"
    assert deleted[0].frame_id == 999


# ---------------------------------------------------------------------------
# _retrieve_task: the per-task cache-hit vs live-fetch accounting
# ---------------------------------------------------------------------------


class _ScriptedClock:
    """``time`` stand-in handing out a fixed sequence of monotonic readings.

    The accounting below is arithmetic on wall-clock deltas, so a real clock
    can only support "roughly zero" assertions — under which ``+=`` and ``=``
    are indistinguishable and a sign flip hides in the noise. Scripting the
    readings makes every field exactly predictable.
    """

    def __init__(self, readings: list[float]) -> None:
        self._readings = iter(readings)

    def monotonic(self) -> float:
        return next(self._readings)


def _fetch_context(client: CvatClient, fake: LoadedFixtures) -> FetchContext:
    return client.prepare_fetch(fake.project.id, project_name=fake.project.name)


def _warm_source(client: CvatClient, task: TaskInfo, ctx: FetchContext, tmp_path: Path) -> CachedAnnotations:
    """Cache the task's shapes, frame metadata and issues through one fetch."""
    source = CachedAnnotations(TaskAnnotationCache(tmp_path / "cache"))
    assert client.fetch_task_through(client.api, task, ctx, source) is not None
    return source


def _accounting_dependencies(fake: LoadedFixtures) -> FetchDependencies:
    return fetch_dependencies(
        FetchTarget(fake.project.id, fake.project.name, Path("unused")), FetchOptions(), organization=""
    )


class TestRetrieveTaskAccounting:
    """``_FetchStats`` is what tells the user how much of a fetch was cached."""

    @pytest.mark.parametrize("cached", [True, False], ids=["hits", "live"])
    def test_counts_and_elapsed_time_accumulate(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        *,
        cached: bool,
    ) -> None:
        """Two retrievals report two of a kind and the *sum* of their durations."""
        fake = normal_fake
        client = CvatClient(CvatConfig(), api=FakeCvatApi(fake))
        ctx = _fetch_context(client, fake)
        task = ctx.tasks[0]
        source = None
        if cached:
            source = _warm_source(client, task, ctx, tmp_path)
        stats = _FetchStats(lock=Lock())

        deps = replace(
            _accounting_dependencies(fake),
            clock=_ScriptedClock([100.0, 101.5, 200.0, 203.0]).monotonic,
        )
        assert _retrieve_task(client, task, ctx, source, stats, deps=deps) is not None
        assert _retrieve_task(client, task, ctx, source, stats, deps=deps) is not None

        counted = (2, pytest.approx(4.5))
        idle = (0, 0.0)
        assert (stats.cache_hits, stats.hit_seconds) == (counted if cached else idle)
        assert (stats.fetched, stats.fetch_seconds) == (idle if cached else counted)

    def test_a_skipped_task_has_its_own_counter(self, normal_fake: LoadedFixtures) -> None:
        """A 5xx skip must not inflate the fetched count or its timer."""
        fake = normal_fake
        api = FakeCvatApi(fake, fail_task_ids={fake.tasks[0].id})
        client = CvatClient(CvatConfig(), api=api)
        ctx = _fetch_context(client, fake)
        stats = _FetchStats(lock=Lock())
        deps = replace(
            _accounting_dependencies(fake),
            clock=_ScriptedClock([100.0, 102.0]).monotonic,
        )

        assert _retrieve_task(client, ctx.tasks[0], ctx, None, stats, deps=deps) is None

        assert stats.skipped_task_ids == [ctx.tasks[0].id]
        assert stats.skipped_seconds == 2.0
        assert (stats.fetched, stats.fetch_seconds) == (0, 0.0)
        assert (stats.cache_hits, stats.hit_seconds) == (0, 0.0)

    def test_force_bypasses_a_populated_cache(self, normal_fake: LoadedFixtures, tmp_path: Path) -> None:
        """``--force`` must re-fetch even when the entry is valid."""
        fake = normal_fake
        client = CvatClient(CvatConfig(), api=FakeCvatApi(fake))
        ctx = _fetch_context(client, fake)
        task = ctx.tasks[0]
        cache = _warm_source(client, task, ctx, tmp_path).cache
        stats = _FetchStats(lock=Lock())

        _retrieve_task(
            client,
            task,
            ctx,
            CachedAnnotations(cache, read=False),
            stats,
            deps=_accounting_dependencies(fake),
        )

        assert (stats.cache_hits, stats.fetched) == (0, 1)


# ---------------------------------------------------------------------------
# _fetch_and_save_tasks: the per-task CSV directory and the skip path
# ---------------------------------------------------------------------------


def _fetch_project(
    api: FakeCvatApi,
    fake: LoadedFixtures,
    output_dir: Path,
    options: FetchOptions,
) -> PartitionResult:
    return fetch_project(
        CvatClient(CvatConfig(), api=api),
        FetchTarget(fake.project.id, fake.project.name, output_dir, None),
        options,
    )


class TestTaskCsvDirectory:
    def test_a_leftover_tasks_directory_is_reused_and_never_removed(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Re-running into an output directory with ``.tasks/`` must not fail.

        A killed run leaves ``.tasks/`` behind, and ``--save-tasks`` leaves it
        behind on purpose; an ordinary fetch never removes that possibly
        unrelated debug directory.
        """
        removals: list[Path] = []

        def rmtree(path: Path, *, ignore_errors: bool = False) -> None:
            removals.append(path)
            if not ignore_errors:
                raise PermissionError(path)

        monkeypatch.setattr(shutil, "rmtree", rmtree)
        fake = normal_fake
        out = tmp_path / "out"
        (out / ".tasks").mkdir(parents=True)

        partition = _fetch_project(FakeCvatApi(fake), fake, out, FetchOptions())

        assert removals == []
        assert (out / ".tasks").is_dir()
        assert len(partition.dataset) > 0

    def test_a_skipped_task_does_not_end_the_loop(self, coco8_fixtures: LoadedFixtures, tmp_path: Path) -> None:
        """A 5xx on the *first* task must not discard every task after it.

        Every existing skip scenario failed the last task, where abandoning
        the loop and continuing it produce the same output.
        """
        fake = build_fake(
            coco8_fixtures,
            ["all-empty", "normal"],
            statuses=["completed", "completed"],
        )
        api = FakeCvatApi(fake, fail_task_ids={fake.tasks[0].id})

        partition = _fetch_project(api, fake, tmp_path / "out", FetchOptions())

        assert set(partition.dataset["task_id"].unique()) == {fake.tasks[1].id}

    def test_a_fetch_that_selects_nothing_writes_readable_csvs(
        self, coco8_fixtures: LoadedFixtures, tmp_path: Path
    ) -> None:
        """``--completed-only`` with no finished task still writes the schema.

        The partition CSVs used to be a lone newline, which
        ``upload``/``whats-new``/``merge`` then failed on with a pandas
        traceback instead of reading an empty dataset.
        """
        fake = build_fake(coco8_fixtures, ["normal"], statuses=["annotation"])
        out = tmp_path / "out"

        partition = _fetch_project(
            FakeCvatApi(fake),
            fake,
            out,
            FetchOptions(completed_only=True),
        )

        assert partition.dataset.empty
        for name in ("dataset.csv", "obsolete.csv", "in_progress.csv", "deleted.csv"):
            df = read_dataset_csv(out / name, set(CSV_COLUMNS))
            assert list(df.columns) == list(CSV_COLUMNS), name
            assert len(df) == 0, name

    def test_a_shapeless_all_deleted_task_still_reports_its_deletions(
        self, coco8_fixtures: LoadedFixtures, tmp_path: Path
    ) -> None:
        """Deleted frames reach deleted.csv even when no annotation row exists.

        The ``all-removed`` fixture keeps its shapes, so the fetch always had
        rows to partition. Without them the frame is column-less, and the
        partition's empty-frame shortcut used to drop the deletions with it.
        """
        fake = build_fake(coco8_fixtures, ["all-removed"], statuses=["completed"])
        shapeless = fake._replace(
            task_data={task_id: (meta, RawAnnotations()) for task_id, (meta, _) in fake.task_data.items()}
        )
        out = tmp_path / "out"

        partition = _fetch_project(FakeCvatApi(shapeless), shapeless, out, FetchOptions())

        assert {d.image_name for d in partition.deleted_images} == set(_IMAGE_NAMES)
        deleted = read_dataset_csv(out / "deleted.csv", set(CSV_COLUMNS))
        assert set(deleted["image_name"]) == set(_IMAGE_NAMES)
        assert len(read_dataset_csv(out / "dataset.csv", set(CSV_COLUMNS))) == 0

    def test_the_saved_per_task_csv_holds_that_task_s_rows(self, normal_fake: LoadedFixtures, tmp_path: Path) -> None:
        """``--save-tasks`` writes real rows in the canonical column order.

        Existing tests only asserted the file exists, which an empty frame or
        an extra index column satisfies just as well.
        """
        fake = normal_fake
        out = tmp_path / "out"

        _fetch_project(
            FakeCvatApi(fake),
            fake,
            out,
            FetchOptions(save_tasks=True),
        )

        task_df = pd.read_csv(out / ".tasks" / f"task_{fake.tasks[0].id}.csv")
        assert list(task_df.columns) == list(CSV_COLUMNS)
        assert set(task_df["task_id"].unique()) == {fake.tasks[0].id}
        assert len(task_df) == len(pd.read_csv(out / "dataset.csv"))


# ---------------------------------------------------------------------------
# _fetch_core: what it forwards to the downloader and to the path population
# ---------------------------------------------------------------------------


class TestFetchCoreImageForwarding:
    """Each argument decides *whether* or *where* images land on disk."""

    _STORAGE = make_cs_info(bucket="bkt", prefix="data/proj", endpoint_url="")

    def _bucket(self, monkeypatch: pytest.MonkeyPatch) -> None:
        objects = {f"data/proj/{name}": b"IMG" for name in _IMAGE_NAMES}
        s3 = FakeS3Client(objects, keyed_by_bucket=False)
        monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _endpoint=None: s3)

    def test_the_given_storage_is_what_gets_downloaded_from(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A caller-supplied storage must reach the downloader.

        The fixture project reports no storage of its own, so dropping the
        argument leaves the downloader with nothing and every image is
        counted as failed — a silent zero-download fetch.
        """
        self._bucket(monkeypatch)
        fake = normal_fake
        images = tmp_path / "images"

        fetch_project(
            CvatClient(CvatConfig(), api=FakeCvatApi(fake)),
            FetchTarget(fake.project.id, fake.project.name, tmp_path / "out", self._STORAGE),
            FetchOptions(images_dir=images),
        )

        assert (images / _IMAGE_NAMES[0]).read_bytes() == b"IMG"

    def test_without_a_storage_the_project_id_finds_one(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With no storage passed, the project id is the only way to get one."""
        self._bucket(monkeypatch)
        fake = normal_fake
        images = tmp_path / "images"

        fetch_project(
            CvatClient(CvatConfig(), api=FakeCvatApi(fake, cloud_storage=self._STORAGE)),
            FetchTarget(fake.project.id, fake.project.name, tmp_path / "out", None),
            FetchOptions(images_dir=images),
        )

        assert (images / _IMAGE_NAMES[0]).read_bytes() == b"IMG"

    def test_the_configured_ignored_prefix_shapes_both_paths(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``ignored_prefix`` reaches the download *and* the CSV path column.

        It strips less of the S3 key than the storage prefix, so the S3
        hierarchy below it survives locally.  Dropping it on either call
        flattens the tree — same file count, different paths, which no
        counter notices.  The two calls are asserted separately because
        each keeps its own copy of the argument.
        """
        self._bucket(monkeypatch)
        fake = normal_fake
        images = tmp_path / "images"
        config_path = write_split_config_yaml(
            tmp_path / "cfg.yaml",
            project_ids={fake.project.name: fake.project.id},
            cache={"projects": {fake.project.name: {"ignored_prefix": "data"}}},
        )

        fetch_project(
            CvatClient(CvatConfig(), api=FakeCvatApi(fake)),
            FetchTarget(fake.project.id, fake.project.name, tmp_path / "out", self._STORAGE),
            FetchOptions(
                images_dir=images,
                config_path=config_path,
            ),
        )

        assert (images / "proj" / _IMAGE_NAMES[0]).read_bytes() == b"IMG"
        assert not (images / _IMAGE_NAMES[0]).exists()

        dataset = pd.read_csv(tmp_path / "out" / "dataset.csv")
        local_paths = set(dataset["image_path"].dropna())
        assert local_paths
        assert all("/images/proj/" in path for path in local_paths)


_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")


def _paths(frame: pd.DataFrame) -> list[str]:
    """Return the non-empty ``image_path`` values of *frame*."""
    return [value for value in frame["image_path"] if isinstance(value, str) and value]


class TestFetchIntoCacheFolders:
    """With ``cache_folders`` a fetch fills the project's image directory of every shared cache folder."""

    _STORAGE = make_cs_info(bucket="bkt", prefix="data/proj", endpoint_url="")

    @staticmethod
    def _bucket(monkeypatch: pytest.MonkeyPatch) -> FakeS3Client:
        objects = {f"data/proj/{name}": b"IMG" for name in _IMAGE_NAMES}
        s3 = FakeS3Client(objects, keyed_by_bucket=False)
        monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _endpoint=None: s3)
        return s3

    @staticmethod
    def _folders(fake: LoadedFixtures, tmp_path: Path, config_path: Path, *, create: bool = True) -> tuple[Path, Path]:
        """List two shared cache folders in the global file of the fixture project."""
        a, b = tmp_path / "a", tmp_path / "b"
        if create:
            a.mkdir()
            b.mkdir()
        write_split_config_yaml(
            config_path,
            project_ids={fake.project.name: fake.project.id},
            cvat={"organization": "my-team"},
            global_sections={"cache_folders": [str(a), str(b)]},
        )
        return a, b

    @staticmethod
    def _client(fake: LoadedFixtures, organization: str | None = "my-team") -> CvatClient:
        client = CvatClient(CvatConfig(), api=FakeCvatApi(fake))
        client.set_organization(organization)
        return client

    def _run(
        self,
        client: CvatClient,
        fake: LoadedFixtures,
        tmp_path: Path,
        options: FetchOptions | None = None,
        *,
        project_name: str | None = None,
    ) -> PartitionResult:
        return fetch_project(
            client,
            FetchTarget(fake.project.id, project_name or fake.project.name, tmp_path / "out", self._STORAGE),
            options or FetchOptions(images_to_cache_folders=True),
        )

    @staticmethod
    def _record_downloads(client: CvatClient, monkeypatch: pytest.MonkeyPatch) -> list[DownloadStats]:
        """Keep the statistics of every download into the folders that *client* runs."""
        recorded: list[DownloadStats] = []
        original = client.download_images_to_folders

        def download(  # noqa: PLR0913, PLR0917 - the signature of the wrapped client method
            annotations: ProjectAnnotations,
            folders: CacheFolders,
            relative_dir: PurePosixPath,
            project_id: int | None = None,
            project_cloud_storage: CloudStorageInfo | None = None,
            ignored_prefix: str | None = None,
        ) -> DownloadStats:
            stats = original(
                annotations,
                folders,
                relative_dir,
                project_id=project_id,
                project_cloud_storage=project_cloud_storage,
                ignored_prefix=ignored_prefix,
            )
            recorded.append(stats)
            return stats

        monkeypatch.setattr(client, "download_images_to_folders", download)
        return recorded

    @staticmethod
    def _project_dir(fake: LoadedFixtures, organization: str = "my-team") -> str:
        return f"images/{organization}/{encode_cache_component(fake.project.name)}.{fake.project.id}"

    def test_fetch_downloads_into_the_project_directory_of_every_folder(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        a, b = self._folders(fake, tmp_path, isolated_config_path)

        partition = self._run(self._client(fake), fake, tmp_path)

        project_dir = self._project_dir(fake)
        for root in (a, b):
            assert (root / project_dir / _IMAGE_NAMES[0]).read_bytes() == b"IMG"
        paths = _paths(partition.dataset)
        assert paths
        assert all(path.startswith(str(a / project_dir)) for path in paths)

    def test_fetch_org_project_selection_uses_that_organization_directory(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        a, _b = self._folders(fake, tmp_path, isolated_config_path)

        self._run(self._client(fake, "other-org"), fake, tmp_path)

        assert (a / "images" / "other-org").is_dir()
        assert not (a / "images" / "my-team").exists()

    def test_fetch_personal_workspace_uses_the_empty_component(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        a, _b = self._folders(fake, tmp_path, isolated_config_path)

        self._run(self._client(fake, None), fake, tmp_path)

        assert (a / "images" / "%empty").is_dir()

    def test_two_projects_with_one_name_get_separate_directories(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        self._folders(normal_fake, tmp_path, isolated_config_path)
        options = FetchOptions(images_to_cache_folders=True)

        five = fetch_dependencies(FetchTarget(5, "proj", tmp_path / "o5"), options, organization="my-team")
        six = fetch_dependencies(FetchTarget(6, "proj", tmp_path / "o6"), options, organization="my-team")

        assert five.images_relpath == PurePosixPath("images/my-team/proj.5")
        assert six.images_relpath == PurePosixPath("images/my-team/proj.6")

    def test_renamed_project_gets_new_directory_old_left_on_disk(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = normal_fake
        s3 = self._bucket(monkeypatch)
        a, _b = self._folders(fake, tmp_path, isolated_config_path)
        client = self._client(fake)

        self._run(client, fake, tmp_path, project_name="old")
        before = output_tree(a / f"images/my-team/old.{fake.project.id}")
        first = sorted(s3.get_calls)
        s3.get_calls.clear()
        self._run(client, fake, tmp_path, project_name="new")

        assert (a / f"images/my-team/new.{fake.project.id}" / _IMAGE_NAMES[0]).exists()
        assert output_tree(a / f"images/my-team/old.{fake.project.id}") == before
        assert first
        assert sorted(s3.get_calls) == first

    def test_image_path_names_next_folder_after_one_is_disabled_mid_run(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        a, b = self._folders(fake, tmp_path, isolated_config_path)
        original = ImageDownloader.download

        def vanish_then_download(
            downloader: ImageDownloader,
            annotations: ProjectAnnotations,
            project_cloud_storage: CloudStorageInfo | None = None,
        ) -> DownloadStats:
            shutil.rmtree(a)
            return original(downloader, annotations, project_cloud_storage=project_cloud_storage)

        monkeypatch.setattr(ImageDownloader, "download", vanish_then_download)

        partition = self._run(self._client(fake), fake, tmp_path)

        assert not a.exists()
        assert _paths(partition.dataset)
        assert all(path.startswith(str(b)) for path in _paths(partition.dataset))

    def test_image_path_skips_a_folder_disabled_mid_run_that_still_holds_the_file(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A folder switched off during the download names no path, even for a file it still holds."""
        fake = normal_fake
        self._bucket(monkeypatch)
        a, b = self._folders(fake, tmp_path, isolated_config_path)
        client = self._client(fake)
        original = client.download_images_to_folders

        def download_then_lose_a(  # noqa: PLR0913, PLR0917 - the signature of the wrapped client method
            annotations: ProjectAnnotations,
            folders: CacheFolders,
            relative_dir: PurePosixPath,
            project_id: int | None = None,
            project_cloud_storage: CloudStorageInfo | None = None,
            ignored_prefix: str | None = None,
        ) -> DownloadStats:
            stats = original(
                annotations,
                folders,
                relative_dir,
                project_id=project_id,
                project_cloud_storage=project_cloud_storage,
                ignored_prefix=ignored_prefix,
            )
            folders.record_error(a, OSError(errno.EIO, "injected"), a)
            return stats

        monkeypatch.setattr(client, "download_images_to_folders", download_then_lose_a)

        partition = self._run(client, fake, tmp_path)

        assert (a / self._project_dir(fake) / _IMAGE_NAMES[0]).read_bytes() == b"IMG"
        paths = _paths(partition.dataset)
        assert len(set(paths)) == len(_IMAGE_NAMES)
        assert all(path.startswith(str(b)) for path in paths)

    @_SKIP_ROOT
    def test_read_only_folders_fetch_reports_absent_images_failed(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        isolated_config_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
    ) -> None:
        fake = normal_fake
        s3 = self._bucket(monkeypatch)
        a, b = self._folders(fake, tmp_path, isolated_config_path)
        held = a / self._project_dir(fake) / _IMAGE_NAMES[0]
        held.parent.mkdir(parents=True)
        held.write_bytes(b"IMG")
        a.chmod(0o555)
        b.chmod(0o555)
        try:
            before = (output_tree(a), output_tree(b))
            s3.get_calls.clear()
            client = self._client(fake)
            downloads = self._record_downloads(client, monkeypatch)

            partition = self._run(client, fake, tmp_path)

            assert s3.get_calls == []
            assert (output_tree(a), output_tree(b)) == before
        finally:
            a.chmod(0o755)
            b.chmod(0o755)
        rows = partition.dataset
        assert all(path.startswith(str(a)) for path in rows.loc[rows["image_name"] == _IMAGE_NAMES[0], "image_path"])
        assert rows.loc[rows["image_name"] != _IMAGE_NAMES[0], "image_path"].map(is_missing).all()
        assert len([m for m in capture_logs if "Ни один общий каталог кэша не доступен для записи" in m]) == 1
        (stats,) = downloads
        assert stats.downloaded == 0
        assert stats.cached == 1
        assert stats.failed == len(_IMAGE_NAMES) - 1
        # The closing advice names the folders, not a run without images that never happened.
        (closing,) = [m for m in capture_logs if "пустым image_path" in m]
        assert "--no-images" not in closing
        assert "cveta2 doctor" in closing

    @_SKIP_ROOT
    def test_read_only_folders_with_an_images_override_warn_about_annotation_entries_only(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        isolated_config_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        monkeypatch.delenv("CVETA2_DISABLE_CACHE", raising=False)
        a, b = self._folders(fake, tmp_path, isolated_config_path)
        a.chmod(0o555)
        b.chmod(0o555)
        try:
            self._run(self._client(fake), fake, tmp_path, FetchOptions(images_dir=tmp_path / "x"))
        finally:
            a.chmod(0o755)
            b.chmod(0o755)

        assert sorted(path.name for path in (tmp_path / "x").iterdir()) == sorted(_IMAGE_NAMES)
        no_writable = [m for m in capture_logs if "Ни один общий каталог кэша не доступен для записи" in m]
        assert len(no_writable) == 1
        # The images were saved, into the override: only the annotation entries have nowhere to go.
        assert "новые изображения" not in no_writable[0]
        assert "записи кэша аннотаций" in no_writable[0]

    def test_draft_lists_the_project_directory_of_every_configured_folder(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        a, b = self._folders(fake, tmp_path, isolated_config_path)

        self._run(self._client(fake), fake, tmp_path)

        project_dir = self._project_dir(fake)
        local_root = yaml.safe_load((tmp_path / "out" / "dataset.yaml").read_text())["images"]["local_root"]
        assert local_root == [str(root / project_dir) for root in (a, b)]

    def test_override_without_annotation_cache_warns_instead_of_stopping(
        self,
        normal_fake: LoadedFixtures,
        tmp_path: Path,
        isolated_config_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
    ) -> None:
        fake = normal_fake
        self._bucket(monkeypatch)
        a, b = self._folders(fake, tmp_path, isolated_config_path, create=False)

        self._run(self._client(fake), fake, tmp_path, FetchOptions(images_dir=tmp_path / "x", use_cache=False))

        assert (tmp_path / "x" / _IMAGE_NAMES[0]).exists()
        assert len([m for m in capture_logs if str(a) in m or str(b) in m]) == 2
        assert not a.exists()
        assert not b.exists()

    @pytest.mark.parametrize("selected", [False, True])
    def test_flag_without_folders_stops_before_cvat(
        self, normal_fake: LoadedFixtures, tmp_path: Path, isolated_config_path: Path, *, selected: bool
    ) -> None:
        """Images meant for the folders of a global file that lists none any more stop the fetch."""
        fake = normal_fake
        write_split_config_yaml(
            isolated_config_path, project_ids={fake.project.name: fake.project.id}, cvat={"organization": "my-team"}
        )
        api = FakeCvatApi(fake)
        client = CvatClient(CvatConfig(), api=api)
        client.set_organization("my-team")
        target = FetchTarget(fake.project.id, fake.project.name, tmp_path / "out", self._STORAGE)
        options = FetchOptions(
            images_to_cache_folders=True, task_selector=[task.id for task in fake.tasks] if selected else None
        )
        run = fetch_selected_tasks if selected else fetch_project

        with pytest.raises(CacheFoldersUnavailableError, match="can be read"):
            run(client, target, options)

        assert api.annotation_calls == []


def _one_frame_connection(
    tmp_path: Path, task: TaskInfo, frame_name: str = "a.jpg"
) -> tuple[cveta2.Connection, FakeCvatApi]:
    """Build a one-task, one-frame project behind the public API."""
    api = FakeCvatApi(
        LoadedFixtures(
            project=ProjectInfo(id=1, name="audit-project"),
            tasks=[task],
            labels=[],
            task_data={task.id: (RawDataMeta([RawFrame(frame_name, 20, 20)]), RawAnnotations())},
        )
    )
    config = tmp_path / "config.yaml"
    config.write_text(f"cache:\n  tasks_root: {tmp_path / 'cache'}\n", encoding="utf-8")
    return cveta2.Connection(client=CvatClient(CvatConfig(), api=api), config_path=config), api


@pytest.mark.parametrize(
    "frame_name",
    ["/images/nested/a.jpg", "images/nested/a.jpg", "a.jpg", "stale/a.jpg"],
)
def test_downloaded_paths_survive_csv_and_cache_hit(tmp_path: Path, frame_name: str) -> None:
    connection, api = _one_frame_connection(tmp_path, make_task(), frame_name)
    storage = make_cs_info(bucket="bucket", prefix="images")
    s3 = FakeS3Client({"bucket/images/nested/a.jpg": b"image"})
    with (
        patch.object(api, "get_project_cloud_storage", return_value=storage),
        patch("cveta2.adapters.s3.download.make_s3_client", return_value=s3),
    ):
        for run in range(2):
            result = cveta2.fetch(
                "audit-project",
                tmp_path / f"out-{run}",
                connection=connection,
                images_dir=tmp_path / "images",
                cache="off",
            )
            row = result.dataset.iloc[0]
            assert row["s3_image_path"] == "images/nested/a.jpg"
            assert row["image_path"] == str(tmp_path / "images" / "nested" / "a.jpg")
    expected = ["bucket/images/nested/a.jpg"]
    if frame_name in {"a.jpg", "stale/a.jpg"}:
        # Each pass first tries the canonical key. The fallback destination is
        # cached on pass two, so its bytes are downloaded only once.
        missing_key = f"bucket/images/{frame_name}"
        expected = [missing_key, *expected, missing_key]
    assert s3.get_calls == expected
    assert s3.head_calls == []


# ---------------------------------------------------------------------------
# Task completion is derived from every job of the task
# ---------------------------------------------------------------------------


def _fetch_with_jobs(tmp_path: Path, jobs: list[RawJob], **api_returns: object) -> PartitionResult:
    """Fetch the one-frame project with *jobs* and patched API answers."""
    connection, api = _one_frame_connection(tmp_path, make_task(status="annotation"))
    with ExitStack() as stack:
        stack.enter_context(patch.object(api, "get_task_jobs", return_value=jobs))
        for name, value in api_returns.items():
            stack.enter_context(patch.object(api, name, return_value=value))
        return cveta2.fetch(
            "audit-project",
            tmp_path / "output",
            connection=connection,
            download_images=False,
            cache="off",
        )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("unfinished_type", ["annotation", "ground_truth"])
def test_overlapping_jobs_never_promote_unfinished_task(tmp_path: Path, unfinished_type: str, *, reverse: bool) -> None:
    finished_type = "ground_truth" if unfinished_type == "annotation" else "annotation"
    jobs = [
        RawJob(1, 0, 0, "annotation", "new", type=unfinished_type),
        RawJob(2, 0, 0, "acceptance", "completed", type=finished_type),
    ]
    if reverse:
        jobs.reverse()

    result = _fetch_with_jobs(tmp_path, jobs)

    assert result.dataset.empty
    assert list(result.in_progress["image_name"]) == ["a.jpg"]
    saved = pd.read_csv(tmp_path / "output" / "in_progress.csv")
    assert not bool(saved.loc[0, "task_completed"])
    assert partition_annotations_df(saved, []).dataset.empty


def test_job_without_exported_frames_still_prevents_completion(tmp_path: Path) -> None:
    jobs = [
        RawJob(1, 0, 0, "acceptance", "completed"),
        RawJob(2, 10, 10, "annotation", "new", type="ground_truth"),
    ]

    result = _fetch_with_jobs(tmp_path, jobs)

    assert result.dataset.empty
    assert result.in_progress.loc[0, "job_state"] == "completed"
    assert not bool(result.in_progress.loc[0, "task_completed"])


_UNFINISHED_GROUND_TRUTH = [
    RawJob(1, 0, 0, "acceptance", "completed"),
    RawJob(2, 0, 0, "annotation", "new", type="ground_truth"),
]


def test_annotated_frames_preserve_unfinished_ground_truth_job(tmp_path: Path) -> None:
    """A bbox must carry task-wide completion independently of its own job."""
    result = _fetch_with_jobs(
        tmp_path,
        _UNFINISHED_GROUND_TRUTH,
        get_task_annotations=RawAnnotations([make_raw_shape(frame=0)]),
    )

    assert result.dataset.empty
    assert result.in_progress["instance_shape"].tolist() == ["box"]
    assert result.in_progress["task_completed"].tolist() == [False]


def test_deleted_frames_preserve_unfinished_ground_truth_job(tmp_path: Path) -> None:
    """Deleting every frame does not make an unfinished job disappear.

    The unfinished task's deletion decides nothing yet: it waits in
    in_progress.csv instead of deleted.csv, still marked unfinished.
    """
    result = _fetch_with_jobs(
        tmp_path,
        _UNFINISHED_GROUND_TRUTH,
        get_task_data_meta=RawDataMeta([RawFrame("a.jpg", 20, 20)], deleted_frames=[0]),
    )

    assert result.deleted_images == []
    assert len(result.pending_deletions) == 1
    assert completed_task_ids(result.dataset, result.pending_deletions) == set()
    saved = pd.read_csv(tmp_path / "output" / "in_progress.csv")
    assert saved[["instance_shape", "task_completed"]].to_numpy().tolist() == [["deleted", False]]
    assert pd.read_csv(tmp_path / "output" / "deleted.csv").empty


@pytest.mark.parametrize("legacy_value", [None, float("nan")])
def test_missing_completion_values_use_legacy_jobs_but_false_excludes_task(
    legacy_value: float | None,
) -> None:
    row = {"job_stage": "acceptance", "job_state": "completed"}
    rows = pd.DataFrame(
        [
            {
                "image_name": "legacy.jpg",
                "task_id": 1,
                **row,
                "task_completed": legacy_value,
            },
            {
                "image_name": "explicit.jpg",
                "task_id": 2,
                **row,
                "task_completed": False,
            },
            {
                "image_name": "other.jpg",
                "task_id": 2,
                **row,
                "task_completed": legacy_value,
            },
        ]
    )
    result = partition_annotations_df(rows, [])
    assert list(result.dataset["image_name"]) == ["legacy.jpg"]
    assert set(result.in_progress["image_name"]) == {"explicit.jpg", "other.jpg"}


# ---------------------------------------------------------------------------
# concurrent task fetching
# ---------------------------------------------------------------------------


def test_concurrent_fetch_produces_the_same_dataset_as_a_serial_one(
    coco8_fixtures: LoadedFixtures, tmp_path: Path
) -> None:
    """Worker count is a throughput knob and must not touch the output.

    Per-task results are merged positionally, so a loop that appended in
    completion order would reorder rows for the same input — invisible
    until two tasks annotate the same image.  Re-fetching a task would
    double its rows and its CVAT load.
    """
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-empty", "all-bboxes-moved", "frames-1-2-removed"],
        statuses=["completed"] * 4,
    )
    options = FetchOptions()

    configure_workers(s3=1, cvat=1)
    serial = _fetch_project(FakeCvatApi(fake), fake, tmp_path / "serial", options)

    configure_workers(s3=1, cvat=8)
    parallel_api = FakeCvatApi(fake)
    parallel = _fetch_project(parallel_api, fake, tmp_path / "parallel", options)

    assert parallel.dataset.equals(serial.dataset)
    assert len(serial.dataset) > 0
    assert sorted(parallel_api.annotation_calls) == sorted(t.id for t in fake.tasks)


def test_a_failing_task_still_aborts_the_whole_fetch(coco8_fixtures: LoadedFixtures, tmp_path: Path) -> None:
    """Concurrency must not turn a fatal error into a partial dataset."""
    fake = build_fake(
        coco8_fixtures,
        ["normal", "all-empty", "all-bboxes-moved", "frames-1-2-removed"],
        statuses=["completed"] * 4,
    )
    api = FakeCvatApi(fake, fail_task_ids={fake.tasks[0].id}, fail_status=403)
    configure_workers(s3=1, cvat=8)

    with pytest.raises(CvatApiError):
        _fetch_project(api, fake, tmp_path / "out", FetchOptions())


# ---------------------------------------------------------------------------
# the draft dataset.yaml of a full fetch
# ---------------------------------------------------------------------------


def test_fetch_project_writes_draft_next_to_partition_csvs(
    normal_fake: LoadedFixtures, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    """The draft lands beside the four CSVs; publication is looked up by CVAT project ID."""
    lookups: list[tuple[int, Path | None]] = []

    def no_publication(project_id: int, *, config_path: Path | None = None) -> None:
        lookups.append((project_id, config_path))

    monkeypatch.setattr("cveta2.composition.workflows.project_publication", no_publication)
    fake = normal_fake
    out = tmp_path / "out"
    config = tmp_path / "personal.yaml"

    fetch_project(
        CvatClient(CvatConfig(), api=FakeCvatApi(fake)),
        FetchTarget(fake.project.id, fake.project.name, out, make_cs_info(bucket="bkt", prefix="data")),
        FetchOptions(config_path=config),
    )

    assert lookups == [(fake.project.id, config)]
    assert {path.name for path in out.iterdir() if path.is_file()} == {
        "dataset.csv",
        "obsolete.csv",
        "in_progress.csv",
        "deleted.csv",
        "dataset.yaml",
    }
    assert yaml.safe_load((out / "dataset.yaml").read_text()) == {
        "clearml": {"output_uri": "s3://bkt/.clearml"},
        "images": {"s3_root": ["s3://bkt/data"]},
    }
    assert any("cveta2 setup --global --project" in message for message in capture_logs)


def test_fetch_selected_tasks_writes_no_draft(normal_fake: LoadedFixtures, tmp_path: Path) -> None:
    """A task fetch cannot be prepared, so it gets no draft."""
    fake = normal_fake
    out = tmp_path / "out"

    fetch_selected_tasks(
        CvatClient(CvatConfig(), api=FakeCvatApi(fake)),
        FetchTarget(fake.project.id, fake.project.name, out, None),
        FetchOptions(task_selector=[fake.tasks[0].name]),
    )

    assert (out / "dataset.csv").is_file()
    assert not (out / "dataset.yaml").exists()


# ---------------------------------------------------------------------------
# A task whose data was never uploaded is skipped, not a failure
# ---------------------------------------------------------------------------


class TestTaskWithoutData:
    """CVAT answers a task without uploaded data with a 400; fetch skips that task."""

    @staticmethod
    def _connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[cveta2.Connection, FakeCvatApi]:
        """Two one-frame completed tasks; task 2 has no data yet. The task cache is on."""
        monkeypatch.setenv("CVETA2_DISABLE_CACHE", "false")
        api = FakeCvatApi(
            LoadedFixtures(
                project=ProjectInfo(id=1, name="audit-project"),
                tasks=[make_task(1, name="ready"), make_task(2, name="still uploading")],
                labels=[],
                task_data={
                    1: (RawDataMeta([RawFrame("a.jpg", 20, 20)]), RawAnnotations()),
                    2: (RawDataMeta([RawFrame("b.jpg", 20, 20)]), RawAnnotations()),
                },
            ),
            no_data_task_ids={2},
        )
        config = tmp_path / "config.yaml"
        config.write_text(f"cache:\n  tasks_root: {tmp_path / 'cache'}\n", encoding="utf-8")
        return cveta2.Connection(client=CvatClient(CvatConfig(), api=api), config_path=config), api

    def test_fetch_skips_it_with_a_notice_and_counts_it_apart(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_info_logs: list[str],
    ) -> None:
        connection, _api = self._connection(tmp_path, monkeypatch)

        result = cveta2.fetch("audit-project", tmp_path / "out", connection=connection, download_images=False)

        assert set(result.dataset["task_id"]) == {1}
        notices = [message for message in capture_info_logs if "#2 'still uploading'" in message]
        assert len(notices) == 1
        assert "не загружены данные" in notices[0]
        summary = next(message for message in capture_info_logs if message.startswith("Обработка задач"))
        assert "без данных: 1" in summary
        assert "пропущено: 0" in summary
        assert not any("выгрузка неполная" in message for message in capture_info_logs)

    def test_it_is_fetched_normally_once_its_data_is_uploaded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing of the skipped task is cached, even with its update time unchanged."""
        connection, api = self._connection(tmp_path, monkeypatch)
        cveta2.fetch("audit-project", tmp_path / "first", connection=connection, download_images=False)
        cached = {path.parent.name for path in (tmp_path / "cache").rglob("*.json")}
        assert "task_1" in cached  # the cache is live in this run
        assert "task_2" not in cached

        api.no_data_task_ids.clear()
        result = cveta2.fetch("audit-project", tmp_path / "second", connection=connection, download_images=False)

        assert set(result.dataset["task_id"]) == {1, 2}
        assert set(result.dataset["image_name"]) == {"a.jpg", "b.jpg"}

    def test_fetch_task_skips_it_beside_a_task_with_data(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        connection, _api = self._connection(tmp_path, monkeypatch)

        rows = cveta2.fetch_task([1, 2], tmp_path / "out", project=1, connection=connection, download_images=False)

        assert set(rows["task_id"]) == {1}
        assert (tmp_path / "out" / "dataset.csv").is_file()

    def test_fetch_task_of_only_tasks_without_data_explains_and_writes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection, _api = self._connection(tmp_path, monkeypatch)
        out = tmp_path / "out"

        with pytest.raises(Cveta2Error) as caught:
            cveta2.fetch_task([2], out, project=1, connection=connection, download_images=False)

        message = str(caught.value)
        assert "#2" in message
        assert "не загружены данные" in message
        assert "HTTP" not in message
        assert "still uploading" not in message  # ADR-0004: errors name tasks by id only
        assert not (out / "dataset.csv").exists()
