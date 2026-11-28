"""End-to-end tests for the upload service against the recording fakes.

``_stage_images``, ``_push_to_cvat`` and ``upload_cvat_dataset`` used to appear
in the suite only as patch targets, so no assertion covered the chain they
drive.  These tests run the real pipeline over :class:`FakeCvatApi` and an
in-memory S3, which is what makes the argument-level behaviour of each step
observable.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast, override
from unittest.mock import Mock

import pandas as pd
import pytest
from botocore.exceptions import ClientError

from cveta2.adapters.files.manifests import (
    get_upload_manifest_dir,
    list_manifests,
    new_manifest,
    save_manifest,
)
from cveta2.adapters.files.shared import replace_shared_bytes
from cveta2.adapters.s3.task_cache import get_task_cache_dir
from cveta2.application.use_cases.upload import (
    UploadOptions,
    UploadOutcome,
    UploadPlan,
    UploadRequest,
    _stage_images,
    request_fingerprint,
    upload_dataset,
)
from cveta2.composition.workflows import upload_cvat_dataset, upload_dependencies
from cveta2.domain.errors import CvatApiError, Cveta2Error
from cveta2.domain.models import CSV_COLUMNS, LabelInfo, ProjectInfo
from cveta2.domain.paths import build_s3_key
from cveta2.domain.upload import UploadInProgressError
from tests.fixtures.fake_cvat_api import FakeCvatApi, RecordedWrites
from tests.fixtures.fake_cvat_project import LoadedFixtures
from tests.fixtures.fake_s3 import FakeS3Client
from tests.helpers import client_with_api, make_cs_info

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cveta2.application.ports.dtos import NewIssue, NewShape, RawDataMeta
    from cveta2.composition.client import CvatClient
    from cveta2.domain.storage import CloudStorageInfo

PROJECT_ID = 7
PROJECT_NAME = "proj"
BUCKET = "test-bucket"
PREFIX = "images"
LABEL = "car"
# Seeded under a month that is not the current one, so the server_file the
# mapping reuses for an already-uploaded image is a fixed literal.
SEEDED_SERVER_FILE = "2020-01/a.jpg"
SEEDED_KEY = f"{PREFIX}/{SEEDED_SERVER_FILE}"
# The task id FakeCvatApi allocates for the first task of an empty project.
NEW_TASK_ID = 1
# The manifest schema the pending annotation mark was added to without a bump.
SCHEMA_3 = 3


def current_month_key(name: str) -> str:
    """S3 key a brand-new image gets: ``<prefix>/<current UTC month>/<name>``."""
    month = datetime.now(tz=UTC).strftime("%Y-%m")
    return f"{PREFIX}/{month}/{name}"


class _ProjectScopedFake(FakeCvatApi):
    """A fake whose project-scoped reads actually depend on the project id.

    :class:`FakeCvatApi` answers ``get_project_labels`` and
    ``get_project_cloud_storage`` identically for every id, so a call that
    passed the wrong project — or ``None`` — was indistinguishable from a
    correct one.  It also counts ``get_task_data_meta`` calls: reusing one
    :class:`~cveta2.application.client.session.TaskWriteSession` across the write
    chain is only observable as the number of metadata fetches.
    """

    def __init__(
        self,
        fixtures: LoadedFixtures,
        *,
        cloud_storage: CloudStorageInfo | None,
    ) -> None:
        """Serve *cloud_storage* for the fixture project only."""
        super().__init__(fixtures)
        self._cloud_storage = cloud_storage
        self.data_meta_calls: list[int] = []

    @override
    def get_project_labels(self, _project_id: int) -> list[LabelInfo]:
        """Return the fixture labels only for the fixture project."""
        if _project_id != self._project.id:
            return []
        return list(self._labels)

    @override
    def get_project_cloud_storage(self, _project_id: int) -> CloudStorageInfo | None:
        """Return the configured storage only for the fixture project."""
        if _project_id != self._project.id:
            return None
        return self._cloud_storage

    @override
    def get_task_data_meta(self, task_id: int) -> RawDataMeta:
        """Record the fetch, then delegate to the in-memory task store."""
        self.data_meta_calls.append(task_id)
        return super().get_task_data_meta(task_id)


class _ListCountingS3(FakeS3Client):
    """In-memory S3 that counts listings and records uploaded keys.

    ``build_server_file_mapping`` hands its listing to ``S3Uploader`` as
    ``existing_keys`` precisely so the bucket is listed once per upload;
    without a counter, dropping that argument is invisible.
    """

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        """Seed the store and start with empty call logs."""
        super().__init__(objects)
        self.list_calls = 0
        self.uploaded_keys: list[str] = []

    @override
    def list_objects_v2(self, **kwargs: str) -> dict[str, Any]:
        """Count the listing, then delegate."""
        self.list_calls += 1
        return super().list_objects_v2(**kwargs)

    @override
    def upload_file(self, filename: str, bucket: str, key: str) -> None:
        """Record the key and store the file, rejecting a non-file path.

        Being handed something that is not a local file is a caller bug,
        not a transient fault.  Letting it surface as the ``OSError`` that
        ``Path.read_bytes`` would raise sends ``s3_retry`` into its
        backoff loop, which stalls the run instead of failing it.
        """
        if not Path(filename).is_file():
            msg = f"S3Uploader was handed a non-file path: {filename!r}"
            raise RuntimeError(msg)
        self.uploaded_keys.append(key)
        super().upload_file(filename, bucket, key)


_DEFAULT_STORAGE = make_cs_info(bucket=BUCKET, prefix=PREFIX)


def make_client(
    *,
    labels: list[str] | None = None,
    cloud_storage: CloudStorageInfo | None = _DEFAULT_STORAGE,
) -> CvatClient:
    """Build a CvatClient over a project-scoped fake with no tasks yet."""
    fixtures = LoadedFixtures(
        project=ProjectInfo(id=PROJECT_ID, name=PROJECT_NAME),
        tasks=[],
        labels=[
            LabelInfo(id=index + 1, name=name) for index, name in enumerate(labels if labels is not None else [LABEL])
        ],
        task_data={},
    )
    api = _ProjectScopedFake(
        fixtures,
        cloud_storage=cloud_storage.model_copy() if cloud_storage else None,
    )
    return client_with_api(api)


def make_s3(monkeypatch: pytest.MonkeyPatch, s3: _ListCountingS3) -> None:
    """Route every ``make_s3_client`` call in the uploader at *s3*."""
    monkeypatch.setattr("cveta2.adapters.s3.upload.make_s3_client", lambda _url=None: s3)


def seeded_bucket(names: list[str]) -> _ListCountingS3:
    """Build a bucket already holding *names* at the prefix root, no month folder.

    That is the layout an earlier upload leaves behind, and the one
    :func:`_seed_manifest_for` assumes when it maps every name to itself.
    Staging refuses an image that is neither local nor on S3, so a test
    that hands the service no ``search_dirs`` seeds its images here.
    """
    return _ListCountingS3({f"{BUCKET}/{build_s3_key(PREFIX, name)}": b"seeded" for name in names})


def make_local_images(tmp_path: Path, names: list[str]) -> Path:
    """Create placeholder files for *names* and return their directory."""
    image_dir = tmp_path / "images"
    image_dir.mkdir(exist_ok=True)
    for name in names:
        (image_dir / name).write_bytes(b"x")
    return image_dir


def annotation_row(name: str, **overrides: object) -> dict[str, object]:
    """One bbox row with the columns the upload chain actually reads."""
    row: dict[str, object] = {
        "image_name": name,
        "instance_label": LABEL,
        "bbox_x_tl": 1.0,
        "bbox_y_tl": 2.0,
        "bbox_x_br": 3.0,
        "bbox_y_br": 4.0,
    }
    row.update(overrides)
    return row


def make_request(  # noqa: PLR0913
    *,
    image_names: list[str],
    deleted_names: list[str] | None = None,
    rows: list[dict[str, object]] | None = None,
    search_dirs: list[Path] | None = None,
    task_name: str = "upload-1",
    resume: bool = False,
    **option_overrides: object,
) -> UploadRequest:
    """Assemble an :class:`UploadRequest` from plain names and rows."""
    frame_rows = rows if rows is not None else [annotation_row(n) for n in image_names]
    plan = UploadPlan(
        annotations=pd.DataFrame(frame_rows),
        image_names=image_names,
        deleted_names=deleted_names if deleted_names is not None else [],
    )
    return UploadRequest(
        project_id=PROJECT_ID,
        project_name=PROJECT_NAME,
        task_name=task_name,
        plan=plan,
        options=UploadOptions(
            search_dirs=search_dirs if search_dirs is not None else [],
            **option_overrides,  # type: ignore[arg-type]
        ),
        dataset_path="dataset.csv",
        labels=("car",),
        resume=resume,
    )


# ---------------------------------------------------------------------------
# _stage_images
# ---------------------------------------------------------------------------


class TestStageImages:
    """The S3 half of the pipeline, run against a real in-memory bucket."""

    def test_reuses_existing_server_file_and_uploads_only_the_new_image(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
    ) -> None:
        """Pin every argument ``_stage_images`` forwards to the S3 helpers.

        The previous ``_stage_images`` test stubbed ``resolve_images`` and
        ``build_server_file_mapping`` out, so nothing distinguished a call
        that passed ``cs_info`` / ``found_images`` /
        ``name_to_server_file`` from one that passed ``None`` or dropped
        the argument.  Running the real helpers over a seeded bucket makes
        each of those visible: ``a.jpg`` is absent locally but keeps the
        month folder it already occupies on S3 — reported missing, *not*
        re-uploaded and not refused — while ``b.jpg`` is assigned the
        current month and uploaded.  A single ``list_objects_v2`` call is
        the contract behind passing ``existing_keys`` down to the uploader.
        """
        s3 = _ListCountingS3({f"{BUCKET}/{SEEDED_KEY}": b"seeded"})
        make_s3(monkeypatch, s3)
        image_dir = make_local_images(tmp_path, ["b.jpg"])
        cs_info = make_cs_info(bucket=BUCKET, prefix=PREFIX)
        client = make_client(cloud_storage=cs_info)
        request = make_request(
            image_names=["a.jpg", "b.jpg"],
            search_dirs=[image_dir],
        )

        staged = _stage_images(client, request, deps=upload_dependencies())

        assert staged.cs_info == cs_info
        assert staged.task_image_names == [SEEDED_KEY, current_month_key("b.jpg")]
        assert staged.annotations["s3_image_path"].tolist() == staged.task_image_names
        image_paths = staged.annotations["image_path"]
        assert pd.isna(image_paths.iloc[0])
        assert image_paths.iloc[1] == str((image_dir / "b.jpg").resolve())
        assert s3.uploaded_keys == [current_month_key("b.jpg")]
        assert s3.list_calls == 1
        assert any("a.jpg" in message for message in capture_logs)

    def test_task_frames_follow_plan_order_with_deleted_last(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Frame order is the plan's (not sorted), deleted names after it."""
        make_s3(monkeypatch, seeded_bucket(["b.jpg", "a.jpg", "c.jpg", "z.jpg"]))
        request = make_request(image_names=["b.jpg", "a.jpg", "c.jpg"], deleted_names=["z.jpg"])

        staged = _stage_images(make_client(), request, deps=upload_dependencies())

        assert staged.task_image_names == [
            "images/b.jpg",
            "images/a.jpg",
            "images/c.jpg",
            "images/z.jpg",
        ]

    @pytest.mark.parametrize("local", [False, True], ids=["s3_only", "also_local"])
    def test_a_server_file_that_repeats_the_prefix_keeps_its_listed_key(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, local: bool
    ) -> None:
        """``images/images/a.jpg`` lists as ``images/a.jpg`` relative to the prefix.

        Re-reading that relative name as a full key dropped one ``images/``:
        the image looked absent from S3, so the upload refused it, or it was
        uploaded a second time under a key the task then did not bind.
        """
        key = f"{PREFIX}/{PREFIX}/a.jpg"
        s3 = _ListCountingS3({f"{BUCKET}/{key}": b"seeded"})
        make_s3(monkeypatch, s3)
        search_dirs = [make_local_images(tmp_path, ["a.jpg"])] if local else []
        request = make_request(image_names=["a.jpg"], search_dirs=search_dirs)

        staged = _stage_images(make_client(), request, deps=upload_dependencies())

        assert staged.task_image_names == [key]
        assert staged.annotations["s3_image_path"].tolist() == [key]
        assert s3.uploaded_keys == []

    def test_missing_cloud_storage_names_the_project(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """The cloud-storage error must carry the project it failed for.

        ``Cveta2Error(None)`` raised on this path was indistinguishable
        from the real message because nothing asserted the text.
        """
        make_s3(monkeypatch, _ListCountingS3())
        client = make_client(cloud_storage=None)
        request = make_request(
            image_names=["a.jpg"],
            search_dirs=[make_local_images(tmp_path, ["a.jpg"])],
        )

        with pytest.raises(Cveta2Error, match=PROJECT_NAME):
            _stage_images(client, request, deps=upload_dependencies())


# ---------------------------------------------------------------------------
# _push_to_cvat / upload_cvat_dataset
# ---------------------------------------------------------------------------


class TestUploadDataset:
    """The full chain: S3 → task → annotations → issues → deleted → complete."""

    def test_pushes_every_step_with_one_metadata_fetch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Cover the whole write chain and pin what each step is handed.

        ``data_meta_calls`` pins the shared write session: every write that
        opens its own session instead adds a metadata fetch.
        """
        s3 = _ListCountingS3()
        make_s3(monkeypatch, s3)
        image_dir = make_local_images(tmp_path, ["a.jpg", "b.jpg", "d.jpg"])
        client = make_client()
        request = make_request(
            image_names=["a.jpg", "b.jpg"],
            deleted_names=["d.jpg"],
            rows=[
                annotation_row("a.jpg", issue_state="new", issue_text="look here"),
                annotation_row("b.jpg", issue_state="", issue_text=""),
            ],
            search_dirs=[image_dir],
            task_name="upload-42",
            segment_size=2,
            image_quality=70,
            complete=True,
        )

        outcome = upload_cvat_dataset(client, request)

        api = client.api
        assert isinstance(api, _ProjectScopedFake)
        spec = api.writes.created_tasks[0]
        assert spec.project_id == PROJECT_ID
        assert spec.name == "upload-42"
        assert spec.cloud_storage_id == make_cs_info().id
        assert spec.segment_size == 2
        assert spec.image_quality == 70
        assert spec.server_files == [current_month_key(name) for name in ("a.jpg", "b.jpg", "d.jpg")]
        assert [shape.frame for shape in api.writes.shapes[NEW_TASK_ID]] == [0, 1]
        assert [issue.message for issue in api.writes.issues] == ["look here"]
        assert api.writes.deleted_frames[NEW_TASK_ID] == [2]
        assert api.writes.job_updates == [(NEW_TASK_ID, "acceptance", "completed")]
        assert api.data_meta_calls == [NEW_TASK_ID]

        assert outcome.task_id == NEW_TASK_ID
        assert outcome.task_name == "upload-42"
        assert outcome.images == 3
        assert outcome.deleted == 1
        assert outcome.annotations == 2
        assert outcome.issues == 1
        assert outcome.jobs == 2

    def test_a_dataset_of_only_deleted_rows_still_creates_the_task(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``deleted.csv`` on its own is a valid upload.

        The annotation frame is empty but keeps every ``CSV_COLUMNS``
        column, exactly as :func:`read_dataset_csv` yields it, so the whole
        write chain — shapes, issues, deleted frames — has to survive
        having nothing to annotate.
        """
        make_s3(monkeypatch, _ListCountingS3())
        image_dir = make_local_images(tmp_path, ["d.jpg"])
        client = make_client()
        request = UploadRequest(
            project_id=PROJECT_ID,
            project_name=PROJECT_NAME,
            task_name="deleted-only",
            plan=UploadPlan(
                annotations=pd.DataFrame(columns=list(CSV_COLUMNS)),
                image_names=[],
                deleted_names=["d.jpg"],
            ),
            options=UploadOptions(search_dirs=[image_dir]),
        )

        outcome = upload_cvat_dataset(client, request)

        api = client.api
        assert isinstance(api, _ProjectScopedFake)
        assert api.writes.created_tasks[0].server_files == [current_month_key("d.jpg")]
        assert api.writes.shapes.get(NEW_TASK_ID) is None
        assert api.writes.deleted_frames[NEW_TASK_ID] == [0]
        assert outcome.images == 1
        assert outcome.deleted == 1
        assert outcome.annotations == 0
        assert outcome.issues == 0

    @pytest.mark.parametrize(
        ("mark_all_deleted", "deleted_names", "expected_frames"),
        [
            pytest.param(True, [], [0, 1], id="mark-all"),
            pytest.param(False, ["d.jpg"], [2], id="deleted-only"),
            pytest.param(False, [], None, id="nothing-deleted"),
        ],
    )
    def test_deleted_frame_matrix(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        mark_all_deleted: bool,
        deleted_names: list[str],
        expected_frames: list[int] | None,
    ) -> None:
        """Each arm of the deleted-frames branch marks a different frame set.

        ``mark_all_deleted`` covers plan images *and* deleted names, the
        ``elif`` covers only the deleted names, and with neither the task
        must be left untouched.  The rows carry no issue columns and
        ``complete`` is off, so no issue and no job update may be written.
        """
        make_s3(monkeypatch, _ListCountingS3())
        image_dir = make_local_images(tmp_path, ["a.jpg", "b.jpg", "d.jpg"])
        client = make_client()
        request = make_request(
            image_names=["a.jpg", "b.jpg"],
            deleted_names=deleted_names,
            search_dirs=[image_dir],
            mark_all_deleted=mark_all_deleted,
        )

        outcome = upload_cvat_dataset(client, request)

        api = client.api
        assert isinstance(api, _ProjectScopedFake)
        assert api.writes.deleted_frames.get(NEW_TASK_ID) == expected_frames
        assert api.data_meta_calls == [NEW_TASK_ID]
        assert api.writes.issues == []
        assert outcome.issues == 0
        assert api.writes.job_updates == []

    @pytest.mark.parametrize(
        ("segment_size", "expected_jobs"),
        [
            # 5 images over segments of 2 need a third, partly filled job:
            # this pins the +segment_size-1 ceiling term.
            pytest.param(2, 3, id="ceil-rounds-up"),
            # 7 // 3 == 2 but 7 / 3 == 2.33, which is what separates the
            # floor division from a plain divide.
            pytest.param(3, 2, id="floor-division"),
        ],
    )
    def test_job_count_is_a_ceiling_division(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        segment_size: int,
        expected_jobs: int,
    ) -> None:
        make_s3(monkeypatch, _ListCountingS3())
        names = [f"img{index}.jpg" for index in range(5)]
        image_dir = make_local_images(tmp_path, names)
        client = make_client()
        request = make_request(
            image_names=names,
            search_dirs=[image_dir],
            segment_size=segment_size,
        )

        outcome = upload_cvat_dataset(client, request)

        assert outcome.jobs == expected_jobs

    def test_invalidates_the_cache_entry_of_the_created_task(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        isolated_config_path: Path,
    ) -> None:
        """The upload must drop the cache entry for *this* project and task.

        A per-project ``tasks_root`` makes all three arguments matter: the
        project id names the directory, the task id names the file, and
        the project name selects the root.  Without it the call resolved
        to the same path however it was spelled.
        """
        make_s3(monkeypatch, _ListCountingS3())
        tasks_root = tmp_path / "per-project"
        isolated_config_path.write_text(
            "cache:\n"
            f"  tasks_root: {tmp_path / 'global'}\n"
            "  projects:\n"
            f"    {PROJECT_NAME}:\n"
            f"      tasks_root: {tasks_root}\n",
            encoding="utf-8",
        )
        cache_dir = get_task_cache_dir(PROJECT_ID, root=tasks_root)
        cache_dir.mkdir(parents=True)
        entry = cache_dir / f"task_{NEW_TASK_ID}.json"
        entry.write_text("{}", encoding="utf-8")
        image_dir = make_local_images(tmp_path, ["a.jpg"])
        client = make_client()
        request = make_request(image_names=["a.jpg"], search_dirs=[image_dir])

        upload_cvat_dataset(client, request)

        assert not entry.exists()


# ---------------------------------------------------------------------------
# upload --resume
# ---------------------------------------------------------------------------


class _InterruptedRunError(RuntimeError):
    """Stands in for the process dying between task creation and the rest."""


def _writes_of(client: CvatClient) -> RecordedWrites:
    """Return the recording fake behind *client*, typed for assertions.

    ``client.api`` is declared as the port, which carries no ``writes``.
    """
    return cast("FakeCvatApi", client.api).writes


@contextmanager
def _dies_attaching_frames(client: CvatClient) -> Iterator[None]:
    """Let the task be created, then fail where a real run would be killed.

    Restores the port method by hand rather than through ``monkeypatch``:
    undoing that would also undo the fixture pointing XDG_CACHE_HOME at
    tmp_path, and the resumed half of the test would look for its manifest
    in the developer's real cache.
    """
    original = client.api.attach_task_data

    def die(_task_id: int, _spec: object) -> None:
        raise _InterruptedRunError

    client.api.attach_task_data = die  # type: ignore[assignment]
    try:
        yield
    finally:
        client.api.attach_task_data = original  # type: ignore[method-assign]


def _seed_manifest_for(client: CvatClient, request: UploadRequest, task_id: int) -> None:
    """Recreate the manifest a finished upload deleted, pointing at *task_id*.

    Standing in for a run that got as far as the annotations and then died
    before it could clean up.
    """
    cs_info = client.detect_project_cloud_storage(PROJECT_ID)
    assert cs_info is not None
    names = [*request.plan.image_names, *request.plan.deleted_names]
    mapping = {name: name for name in names}
    manifest = new_manifest(
        dataset_path=request.dataset_path,
        fingerprint=request_fingerprint(request),
        project_id=PROJECT_ID,
        task_name=request.task_name,
        cs_info=cs_info,
        name_to_server_file=mapping,
        task_image_names=[build_s3_key(cs_info.prefix, mapping[n]) for n in names],
        host=client.host,
        intent_complete=True,
    )
    manifest.task_id = task_id
    save_manifest(manifest)


@contextmanager
def _dies_uploading_annotations(client: CvatClient, *, lands: bool = False) -> Iterator[list[NewShape]]:
    """Die inside the annotation write, keeping the shapes it was sent.

    Without *lands* the write never reached CVAT; with it, CVAT stored the
    shapes and only the reply was lost.  The yielded list receives the
    shapes either way, so a test can replay them as a write landing late.
    """
    original = client.api.put_task_shapes
    sent: list[NewShape] = []

    def die(task_id: int, shapes: list[NewShape]) -> None:
        sent.extend(shapes)
        if lands:
            original(task_id, shapes)
        raise _InterruptedRunError

    client.api.put_task_shapes = die  # type: ignore[method-assign]
    try:
        yield sent
    finally:
        client.api.put_task_shapes = original  # type: ignore[method-assign]


class _RecordingSleep:
    """Injected resume wait: records each delay and may act during it."""

    def __init__(self, during: Callable[[], None] | None = None) -> None:
        self.waits: list[float] = []
        self._during = during

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        if self._during is not None:
            self._during()


def _upload_waiting_with(client: CvatClient, request: UploadRequest, sleep: _RecordingSleep) -> UploadOutcome:
    """Run the upload with *sleep* standing in for the real resume wait."""
    return upload_dataset(client, request, deps=upload_dependencies(sleep=sleep))


def _drop_pending_mark(client: CvatClient) -> None:
    """Rewrite the one manifest as a schema-3 file, which has no pending mark."""
    (path,) = get_upload_manifest_dir(PROJECT_ID, host=client.host).glob("*.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    del raw["annotations_pending"]
    assert raw["schema_version"] == SCHEMA_3
    path.write_text(json.dumps(raw), encoding="utf-8")


def _resume_request(image_names: list[str]) -> UploadRequest:
    """Build the same request the interrupted run used, with --resume set."""
    return make_request(image_names=image_names, resume=True)


class TestResume:
    """Recovery is driven by reading CVAT back, not by trusting the manifest.

    The manifest exists to know *which* task to look at; what that task
    already holds is a question only the server can answer, because losing
    track of it is the failure being recovered from.
    """

    def test_a_manifest_from_another_host_cannot_delete_a_task(self, monkeypatch: pytest.MonkeyPatch) -> None:
        first = make_client()
        second = make_client()
        second._cfg = second._cfg.model_copy(update={"host": "http://other-cvat"})
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))
        with _dies_attaching_frames(first), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(first, make_request(image_names=["a.jpg"]))
        unrelated_id = second.create_upload_task(PROJECT_ID, "unrelated", [], 1)

        with pytest.raises(Cveta2Error):
            upload_cvat_dataset(second, _resume_request(["a.jpg"]))

        assert second.get_task(unrelated_id).name == "unrelated"
        assert _writes_of(second).deleted_tasks == []
        assert _writes_of(second).shapes == {}
        assert len(_writes_of(second).created_tasks) == 1
        assert len(list_manifests(PROJECT_ID, host=first.host)) == 1

    @pytest.mark.parametrize("frames", [[], ["a.jpg"]])
    def test_a_task_in_another_project_is_never_resumed_or_deleted(
        self, monkeypatch: pytest.MonkeyPatch, frames: list[str]
    ) -> None:
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))
        task_id = client.create_upload_task(999, "unrelated", frames, 1)
        _seed_manifest_for(client, make_request(image_names=["a.jpg"]), task_id)

        with pytest.raises(Cveta2Error) as caught:
            upload_cvat_dataset(client, _resume_request(["a.jpg"]))

        assert "999" in str(caught.value)
        assert str(PROJECT_ID) in str(caught.value)
        assert client.get_task(task_id).project_id == 999
        assert _writes_of(client).deleted_tasks == []
        assert _writes_of(client).shapes == {}
        assert len(_writes_of(client).created_tasks) == 1
        assert len(list_manifests(PROJECT_ID, host=client.host)) == 1

    def test_a_fresh_upload_leaves_no_manifest_behind(
        self, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
    ) -> None:
        """A finished upload has nothing to resume; a stale file would mislead.

        The stranded-task warning keys on a real stranded task, so a first
        run warns about nothing.
        """
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))

        upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))

        assert list_manifests(PROJECT_ID, host=client.host) == []
        assert not any("--resume" in message for message in capture_logs)

    def test_the_task_id_is_recorded_before_the_frames_are_attached(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """That window is the whole reason the port call was split in two.

        A crash while CVAT processes the images leaves a task that only the
        manifest knows about; without this checkpoint it is orphaned.
        """
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))

        pending = list_manifests(PROJECT_ID, host=client.host)
        assert len(pending) == 1
        assert pending[0].task_id is not None

    def test_resume_stops_when_frame_attachment_is_uncertain(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An empty read-back cannot prove background attachment did not commit."""
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        stranded = list_manifests(PROJECT_ID, host=client.host)[0].task_id

        with pytest.raises(Cveta2Error, match="кадры"):
            upload_cvat_dataset(client, _resume_request(names))
        assert _writes_of(client).deleted_tasks == []
        assert len(_writes_of(client).created_tasks) == 1
        assert list_manifests(PROJECT_ID, host=client.host)[0].task_id == stranded

    def test_resume_of_a_finished_task_keeps_it_and_writes_nothing_twice(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The common recovery: the server finished, only the reply was lost.

        Recreating would abandon a fully processed task and pay for the
        upload twice.  ``put_task_shapes`` appends and issues are one
        request each, so a second pass would double every bbox and every
        annotator comment — the corruption the read-back exists to prevent.
        """
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))
        rows = [
            annotation_row("a.jpg", issue_state="new", issue_text="смотри"),
            annotation_row("b.jpg"),
        ]
        request = make_request(image_names=names, rows=rows)

        outcome = upload_cvat_dataset(client, request)
        shapes_before = len(_writes_of(client).shapes[outcome.task_id])
        _seed_manifest_for(client, request, outcome.task_id)

        resumed = upload_cvat_dataset(client, make_request(image_names=names, rows=rows, resume=True))

        assert resumed.task_id == outcome.task_id
        assert _writes_of(client).deleted_tasks == []
        assert len(_writes_of(client).created_tasks) == 1
        assert shapes_before == len(names)
        assert len(_writes_of(client).shapes[outcome.task_id]) == shapes_before
        assert len(_writes_of(client).issues) == 1

    def test_resume_refuses_a_task_built_from_different_frames(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Guessing which frames it holds would misplace every annotation."""
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg", "b.jpg"]))

        outcome = upload_cvat_dataset(client, make_request(image_names=["a.jpg", "b.jpg"]))
        request = make_request(image_names=["a.jpg"])
        _seed_manifest_for(client, request, outcome.task_id)

        with pytest.raises(Cveta2Error, match="кадры"):
            upload_cvat_dataset(client, _resume_request(["a.jpg"]))

    def test_resume_waits_then_uploads_annotations_the_first_run_never_reached(
        self, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
    ) -> None:
        """The run died inside the annotation write, which never landed.

        An empty task cannot prove the write did not happen, so resume waits
        once, reads the task again and only then sends the shapes, once.
        """
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_uploading_annotations(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        stranded = list_manifests(PROJECT_ID, host=client.host)[0]
        assert stranded.annotations_pending is True

        sleep = _RecordingSleep()
        outcome = _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == [30.0]
        assert any("30" in line and "аннотац" in line for line in capture_info_logs)
        assert outcome.task_id == stranded.task_id
        assert outcome.annotations == len(names)
        assert len(_writes_of(client).shapes[outcome.task_id]) == len(names)
        assert _writes_of(client).deleted_tasks == []

    def test_resume_reuses_a_lost_reply_annotation_write(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The shapes landed and only the reply was lost: nothing is sent again."""
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_uploading_annotations(client, lands=True), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))

        sleep = _RecordingSleep()
        outcome = _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == []
        assert outcome.annotations == len(names)
        assert len(_writes_of(client).shapes[outcome.task_id]) == len(names)

    def test_resume_reuses_annotations_that_land_during_the_wait(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The interrupted write commits while resume waits; it is not repeated."""
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))
        with _dies_uploading_annotations(client) as sent, pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        task_id = list_manifests(PROJECT_ID, host=client.host)[0].task_id
        assert task_id is not None

        sleep = _RecordingSleep(lambda: client.api.put_task_shapes(task_id, sent))
        outcome = _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == [30.0]
        assert outcome.annotations == len(names)
        assert len(_writes_of(client).shapes[task_id]) == len(names)

    def test_resume_refuses_different_annotations_that_land_during_the_wait(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Shapes that appear during the wait but differ stop the upload."""
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))
        with _dies_uploading_annotations(client) as sent, pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        task_id = list_manifests(PROJECT_ID, host=client.host)[0].task_id
        assert task_id is not None

        sleep = _RecordingSleep(lambda: client.api.put_task_shapes(task_id, sent[:1]))
        with pytest.raises(Cveta2Error, match="не совпадают"):
            _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == [30.0]
        assert len(_writes_of(client).shapes[task_id]) == 1

    def test_resume_after_a_failed_clearing_save_reuses_the_written_annotations(
        self, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
    ) -> None:
        """The write succeeded but the pending mark could not be cleared, then the run died.

        The stale mark must not cost a wait or a second write: the task
        already holds exactly the expected shapes.
        """
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))
        marked: list[bool] = []

        def refuse_clearing(target: Path, data: bytes) -> None:
            pending = json.loads(data)["annotations_pending"]
            if marked and not pending:
                raise OSError("disk full")
            if pending:
                marked.append(True)
            replace_shared_bytes(target, data)

        # The run dies after the write, before it can record completion.
        dies_after_write = Mock(side_effect=_InterruptedRunError)
        with monkeypatch.context() as broken:
            broken.setattr("cveta2.adapters.files.manifests.replace_shared_bytes", refuse_clearing)
            with pytest.raises(_InterruptedRunError):
                upload_dataset(
                    client,
                    make_request(image_names=names),
                    deps=replace(upload_dependencies(sleep=_RecordingSleep()), invalidate=dies_after_write),
                )
        stranded = list_manifests(PROJECT_ID, host=client.host)[0]
        assert stranded.annotations_pending is True
        assert any("disk full" in line for line in capture_logs)

        sleep = _RecordingSleep()
        outcome = _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == []
        assert outcome.task_id == stranded.task_id
        assert outcome.annotations == len(names)
        assert len(_writes_of(client).shapes[outcome.task_id]) == len(names)

    def test_a_schema_3_manifest_blocks_a_fresh_run_and_resumes_without_waiting(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A state file written before the pending mark existed keeps working.

        It still names the task, so a plain re-run cannot create a second
        one; without the mark an empty task gets its annotations at once.
        """
        client = make_client()
        names = ["a.jpg", "b.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))
        with _dies_uploading_annotations(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        _drop_pending_mark(client)

        with pytest.raises(Cveta2Error, match="--resume"):
            _upload_waiting_with(client, make_request(image_names=names), _RecordingSleep())
        sleep = _RecordingSleep()
        outcome = _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == []
        assert len(_writes_of(client).created_tasks) == 1
        assert len(_writes_of(client).shapes[outcome.task_id]) == len(names)

    def test_resume_without_a_matching_manifest_reports_the_others(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The likely mistake is a different CSV, so name what *is* pending."""
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))

        with pytest.raises(Cveta2Error, match=r"dataset\.csv") as caught:
            upload_cvat_dataset(client, _resume_request(["other.jpg"]))

        assert "--resume" in str(caught.value)

    def test_resume_with_nothing_pending_says_so(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = make_client()
        make_s3(monkeypatch, _ListCountingS3())

        with pytest.raises(Cveta2Error, match="нечего продолжать"):
            upload_cvat_dataset(client, _resume_request(["a.jpg"]))

    def test_resume_keeps_the_server_paths_the_first_run_chose(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """``_assign_month_folder`` reads the clock.

        A run resumed in a later month would otherwise place its remaining
        images in a different folder than the frame order already promised,
        and the task would bind keys that do not exist.
        """
        client = make_client()
        make_s3(monkeypatch, _ListCountingS3())
        names = ["a.jpg", "b.jpg"]
        image_dir = make_local_images(tmp_path, names)
        monkeypatch.setattr(
            "cveta2.adapters.s3.upload._assign_month_folder",
            lambda name: f"2026-01/{name}",
        )

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names, search_dirs=[image_dir]))
        pinned = list_manifests(PROJECT_ID, host=client.host)[0]

        # The clock has moved on, and the bucket lost what the first run put
        # there, so a recomputed mapping would send every image somewhere new.
        make_s3(monkeypatch, _ListCountingS3())
        monkeypatch.setattr(
            "cveta2.adapters.s3.upload._assign_month_folder",
            lambda name: f"9999-12/{name}",
        )
        # Simulate attachment having completed after the interrupted response.
        assert pinned.task_id is not None
        spec = _writes_of(client).created_tasks[-1]
        client.api.attach_task_data(pinned.task_id, spec)
        upload_cvat_dataset(
            client,
            make_request(image_names=names, search_dirs=[image_dir], resume=True),
        )

        attached = _writes_of(client).created_tasks[-1].server_files
        assert attached == pinned.task_image_names
        assert all("2026-01" in key for key in attached)


class TestManifestLifecycle:
    def test_a_fresh_run_refuses_to_forget_a_stranded_task(
        self, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
    ) -> None:
        """Overwriting the manifest loses the only record of that task id.

        Without the warning the task stays in CVAT with nothing pointing at
        it, and `--resume` can no longer reach it.
        """
        client = make_client()
        names = ["a.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        stranded = list_manifests(PROJECT_ID, host=client.host)[0].task_id

        with pytest.raises(Cveta2Error, match="--resume") as caught:
            upload_cvat_dataset(client, make_request(image_names=names))
        assert str(stranded) in str(caught.value)
        assert len(_writes_of(client).created_tasks) == 1
        assert capture_logs


class TestUnsafeImageNames:
    """An image name is a path below the search roots and the storage prefix."""

    @pytest.mark.parametrize(
        ("bad", "deleted"),
        [
            ("../private.jpg", False),
            ("sub/../../private.jpg", False),
            ("/etc/private.jpg", False),
            ("C:/private.jpg", False),
            ("sub\\private.jpg", False),
            ("bad\x00.jpg", False),
            ("", False),
            ("./private.jpg", False),
            ("sub/./private.jpg", False),
            ("sub//private.jpg", False),
            ("sub/private.jpg/", False),
            ("../private.jpg", True),
            ("sub/./private.jpg", True),
        ],
        ids=[
            "parent",
            "nested_parent",
            "absolute",
            "drive",
            "backslash",
            "nul",
            "empty",
            "leading_dot",
            "nested_dot",
            "empty_component",
            "trailing_slash",
            "deleted_parent",
            "deleted_nested_dot",
        ],
    )
    def test_is_refused_before_any_lookup_or_remote_effect(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str, *, deleted: bool
    ) -> None:
        s3 = _ListCountingS3()
        make_s3(monkeypatch, s3)
        client = make_client()
        image_dir = make_local_images(tmp_path, ["a.jpg"])
        request = (
            make_request(image_names=["a.jpg"], deleted_names=[bad], search_dirs=[image_dir])
            if deleted
            else make_request(image_names=["a.jpg", bad], search_dirs=[image_dir])
        )

        with pytest.raises(Cveta2Error) as caught:
            upload_cvat_dataset(client, request)

        assert repr(bad) in str(caught.value)
        assert "'a.jpg'" not in str(caught.value)
        assert s3.list_calls == 0
        assert s3.uploaded_keys == []
        assert _writes_of(client).created_tasks == []
        assert list_manifests(PROJECT_ID, host=client.host) == []

    def test_a_subfolder_name_is_allowed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        name = "2026-02/a.jpg"
        image_dir = tmp_path / "images"
        (image_dir / "2026-02").mkdir(parents=True)
        (image_dir / name).write_bytes(b"x")
        make_s3(monkeypatch, _ListCountingS3())

        outcome = upload_cvat_dataset(make_client(), make_request(image_names=[name], search_dirs=[image_dir]))

        assert outcome.images == 1


@contextmanager
def _create_answers(client: CvatClient, status: int) -> Iterator[None]:
    """Make the next task create fail with *status* before any task id exists."""
    original = client.api.create_task

    def refuse(_spec: object) -> int:
        raise CvatApiError(f"create answered {status}", status_code=status)

    client.api.create_task = refuse  # type: ignore[assignment,method-assign]
    try:
        yield
    finally:
        client.api.create_task = original  # type: ignore[method-assign]


@pytest.mark.parametrize("column", ["bbox_x_tl", "custom_numeric_property"])
@pytest.mark.parametrize("value", [float("inf"), float("-inf")])
def test_nonfinite_upload_intent_is_typed_before_remote_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, column: str, value: float
) -> None:
    client = make_client()
    s3 = _ListCountingS3()
    make_s3(monkeypatch, s3)
    image_dir = make_local_images(tmp_path, ["a.jpg"])
    row = annotation_row("a.jpg", instance_label="", instance_shape="none")
    row[column] = value

    with pytest.raises(Cveta2Error, match=r"a\.jpg") as caught:
        upload_cvat_dataset(client, make_request(image_names=["a.jpg"], rows=[row], search_dirs=[image_dir]))

    assert isinstance(caught.value.__cause__, ValueError)
    assert s3.list_calls == 0
    assert s3.objects == {}
    assert _writes_of(client).created_tasks == []
    assert not get_upload_manifest_dir(PROJECT_ID, host=client.host).exists()


class TestCreateRejection:
    """A definitive refusal of the create is not an unknown outcome."""

    @pytest.mark.parametrize("status", [400, 403, 409])
    @pytest.mark.parametrize("resume", [False, True], ids=["rerun", "resume"])
    def test_a_rejected_create_can_be_run_again(
        self, monkeypatch: pytest.MonkeyPatch, status: int, *, resume: bool
    ) -> None:
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))

        with _create_answers(client, status), pytest.raises(CvatApiError):
            upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))
        outcome = upload_cvat_dataset(client, make_request(image_names=["a.jpg"], resume=resume))

        assert len(_writes_of(client).created_tasks) == 1
        assert outcome.task_id == NEW_TASK_ID
        assert list_manifests(PROJECT_ID, host=client.host) == []

    @pytest.mark.parametrize("status", [0, 408, 429, 500, 503])
    @pytest.mark.parametrize("resume", [False, True], ids=["rerun", "resume"])
    def test_an_uncertain_create_still_refuses_and_names_the_manifest(
        self, monkeypatch: pytest.MonkeyPatch, status: int, *, resume: bool
    ) -> None:
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))
        request = make_request(image_names=["a.jpg"])
        manifest_file = get_upload_manifest_dir(PROJECT_ID, host=client.host) / f"{request_fingerprint(request)}.json"

        with _create_answers(client, status), pytest.raises(CvatApiError):
            upload_cvat_dataset(client, request)
        with pytest.raises(Cveta2Error) as caught:
            upload_cvat_dataset(client, make_request(image_names=["a.jpg"], resume=resume))

        message = str(caught.value)
        assert str(manifest_file) in message
        assert "None" not in message
        assert "Результат создания задачи неизвестен; проверьте CVAT вручную." in message
        assert f"Если задача не создана, удалите состояние загрузки {manifest_file} и повторите команду." in message
        assert _writes_of(client).created_tasks == []
        assert list_manifests(PROJECT_ID, host=client.host)[0].creation_pending


class TestConcurrentUploads:
    """Two runs of one upload would both pass the manifest check."""

    @staticmethod
    def _start_another_run_while_listing(
        monkeypatch: pytest.MonkeyPatch, s3: _ListCountingS3, start: Callable[[], None]
    ) -> None:
        """Start *start* once, during the first run's bucket listing.

        That is before the first run has saved any manifest, the window in
        which both runs pass the "unfinished upload" check.
        """
        original = s3.list_objects_v2
        started: list[bool] = []

        def list_then_start(**kwargs: str) -> dict[str, Any]:
            if not started:
                started.append(True)
                start()
            return original(**kwargs)

        monkeypatch.setattr(s3, "list_objects_v2", list_then_start)

    def test_a_second_run_of_the_same_upload_is_refused_while_the_first_holds_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = make_client()
        s3 = seeded_bucket(["a.jpg"])
        make_s3(monkeypatch, s3)
        refusals: list[UploadInProgressError] = []

        def second_run() -> None:
            with pytest.raises(UploadInProgressError) as caught:
                upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))
            refusals.append(caught.value)

        self._start_another_run_while_listing(monkeypatch, s3, second_run)
        outcome = upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))

        assert len(refusals) == 1
        assert len(_writes_of(client).created_tasks) == 1
        assert outcome.task_id == NEW_TASK_ID

    def test_a_different_upload_is_not_blocked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = make_client()
        s3 = seeded_bucket(["a.jpg", "b.jpg"])
        make_s3(monkeypatch, s3)

        def other_upload() -> None:
            upload_cvat_dataset(client, make_request(image_names=["b.jpg"]))

        self._start_another_run_while_listing(monkeypatch, s3, other_upload)

        upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))

        assert len(_writes_of(client).created_tasks) == 2

    def test_the_lock_is_released_when_a_run_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))

        with _create_answers(client, 400), pytest.raises(CvatApiError):
            upload_cvat_dataset(client, make_request(image_names=["a.jpg"]))

        assert upload_cvat_dataset(client, make_request(image_names=["a.jpg"])).task_id == NEW_TASK_ID

    def test_without_os_locks_the_upload_still_runs_unlocked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Where ``fcntl`` is missing no lock file is touched at all."""
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))
        monkeypatch.setattr("cveta2.adapters.files.manifests.fcntl", None)
        monkeypatch.delattr("os.fchmod", raising=False)

        assert upload_cvat_dataset(client, make_request(image_names=["a.jpg"])).task_id == NEW_TASK_ID
        assert list(get_upload_manifest_dir(PROJECT_ID, host=client.host).glob("*.lock")) == []


class TestS3FailureAbortsBeforeTaskCreation:
    def test_a_failed_transfer_stops_the_upload(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every name enters ``server_files`` whether it uploaded or not.

        Continuing would bind a key that is not on S3, and the only signal
        would be CVAT failing to process the data — after the task exists
        and there is something to clean up.
        """

        class _FailingS3(_ListCountingS3):
            @override
            def upload_file(self, filename: str, _bucket: str, _key: str) -> None:
                # AccessDenied rather than a transport error: the retry
                # policy correctly backs off on the latter, and this test is
                # about what happens once the transfer has finally failed.
                raise ClientError(
                    {"Error": {"Code": "AccessDenied", "Message": filename}},
                    "PutObject",
                )

        client = make_client()
        make_s3(monkeypatch, _FailingS3())
        image_dir = make_local_images(tmp_path, ["a.jpg"])

        with pytest.raises(Cveta2Error) as caught:
            upload_cvat_dataset(
                client,
                make_request(image_names=["a.jpg"], search_dirs=[image_dir]),
            )

        assert f"s3://{BUCKET}/{PREFIX}" in str(caught.value)
        assert _writes_of(client).created_tasks == []

    @pytest.mark.parametrize("deleted", [False, True])
    def test_an_image_found_nowhere_stops_the_upload(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, deleted: bool
    ) -> None:
        """A name that is neither local nor on S3 reaches the same dead end.

        Bound into the task anyway, CVAT would reject the data after the
        task and its manifest exist, and every ``--resume`` would recreate
        the empty task and fail again without ever naming the image.
        """
        s3 = _ListCountingS3()
        make_s3(monkeypatch, s3)
        client = make_client()
        image_dir = make_local_images(tmp_path, ["a.jpg"])

        with pytest.raises(Cveta2Error, match=r"c\.jpg") as caught:
            upload_cvat_dataset(
                client,
                make_request(
                    image_names=["a.jpg"] if deleted else ["a.jpg", "c.jpg"],
                    deleted_names=["c.jpg"] if deleted else [],
                    search_dirs=[image_dir],
                ),
            )

        assert "a.jpg" not in str(caught.value)
        assert s3.objects == {}
        assert s3.uploaded_keys == []
        assert _writes_of(client).created_tasks == []
        assert list_manifests(PROJECT_ID, host=client.host) == []


class TestResumeWithIssues:
    def test_partial_same_text_issues_resume_each_bbox(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = make_client()
        make_s3(monkeypatch, seeded_bucket(["a.jpg"]))
        rows = [annotation_row("a.jpg", issue_state="new", issue_text="проверь", bbox_x_tl=x) for x in (1.0, 2.0)]
        original = client.api.create_issue
        calls = 0

        def interrupt_second(issue: NewIssue) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise CvatApiError("interrupted")
            original(issue)

        with monkeypatch.context() as interrupted:
            interrupted.setattr(client.api, "create_issue", interrupt_second)
            with pytest.raises(CvatApiError):
                upload_cvat_dataset(client, make_request(image_names=["a.jpg"], rows=rows))

        assert len(_writes_of(client).issues) == 1
        outcome = upload_cvat_dataset(client, make_request(image_names=["a.jpg"], rows=rows, resume=True))
        assert outcome.issues == 1
        assert [issue.position for issue in _writes_of(client).issues] == [
            [1.0, 2.0, 3.0, 4.0],
            [2.0, 2.0, 3.0, 4.0],
        ]
        assert list_manifests(PROJECT_ID, host=client.host) == []


class TestResumeAfterManualDeletion:
    def test_a_task_deleted_in_the_ui_is_recreated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Deleting the stranded task by hand is the likeliest intervention.

        Without this the read-back raises a bare 404 — correctly not
        retried, and unhelpful: the run has everything it needs to start
        over.
        """
        client = make_client()
        names = ["a.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        stranded = list_manifests(PROJECT_ID, host=client.host)[0].task_id
        assert stranded is not None
        client.delete_task(stranded)

        outcome = upload_cvat_dataset(client, _resume_request(names))

        assert outcome.images == len(names)
        assert list_manifests(PROJECT_ID, host=client.host) == []

    def test_a_replacement_for_a_task_with_an_interrupted_write_does_not_wait(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pending annotation mark belongs to the deleted task, not its replacement."""
        client = make_client()
        names = ["a.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_uploading_annotations(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))
        stranded = list_manifests(PROJECT_ID, host=client.host)[0].task_id
        assert stranded is not None
        client.delete_task(stranded)

        sleep = _RecordingSleep()
        outcome = _upload_waiting_with(client, _resume_request(names), sleep)

        assert sleep.waits == []
        assert len(_writes_of(client).created_tasks) == 2
        assert outcome.annotations == len(names)

    def test_another_error_reading_the_task_still_surfaces(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Only 404 means "gone"; a 500 must not be read as one."""
        client = make_client()
        names = ["a.jpg"]
        make_s3(monkeypatch, seeded_bucket(names))

        with _dies_attaching_frames(client), pytest.raises(_InterruptedRunError):
            upload_cvat_dataset(client, make_request(image_names=names))

        def boom(_task_id: int) -> int:
            raise CvatApiError("server error", status_code=500)

        monkeypatch.setattr(client.api, "get_task_size", boom)

        with pytest.raises(CvatApiError):
            upload_cvat_dataset(client, _resume_request(names))
