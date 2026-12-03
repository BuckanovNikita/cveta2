"""Live shared cache folders: fetch, task changes, upload and s3-sync against the session's CVAT and MinIO.

Requires a running, seeded session (see ``lifecycle.py up``). Every command
runs in-process through ``CliApp`` with a personal and a global file under
``tmp_path``; the global file lists two shared cache folders. The tests create
their own tasks (in the seeded project only for ``fetch-task`` and a task
subcommand) and their own projects named after the run tag on the seeded cloud
storage, and remove them, their uploaded objects and their S3 cache mirror
entries in ``finally``. The cloud storage records the in-cluster MinIO
endpoint, so only the endpoint of the detected storage is rewritten to the
host-side one; the project and cloud storage reads still run.
"""

from __future__ import annotations

import os
import re
import shutil
from typing import TYPE_CHECKING, Any

import boto3
import pandas as pd
import pytest
import yaml
from cvat_sdk import make_client
from cvat_sdk.api_client import models as cvat_models
from cvat_sdk.core.helpers import get_paginated_collection
from loguru import logger

import cveta2.adapters.s3.download as s3_download
import cveta2.adapters.s3.task_cache as s3_task_cache
import cveta2.adapters.s3.upload as s3_upload
from cveta2.adapters.cvat.sdk_adapter import SdkCvatApiAdapter
from cveta2.adapters.cvat.storage import parse_cloud_storage
from cveta2.composition.client import CvatClient
from cveta2.domain.cache_folders import TASKS_SUBDIR, project_images_relpath, project_tasks_relpath
from cveta2.interfaces.cli import CliApp
from tests.helpers import write_split_config_yaml
from tests.integration.conftest import _make_sdk_client, make_integration_config, seeded_project_name
from tests.integration.test_e2e import _two_job_task_with_boxes
from tests.integration.test_upload import COCO8_IMAGES_DIR, IMAGE_NAMES, _get_project_and_storage

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from cveta2.adapters.config.settings import CvatConfig
    from cveta2.domain.storage import CloudStorageInfo

_TASK_READS = ("get_task_annotations", "get_task_data_meta", "get_task_issues")
_ANNOTATION_READS = (*_TASK_READS, "get_job_annotations")
_SPIED = (*_ANNOTATION_READS, "get_task_jobs", "update_job")
_COUNTERS = re.compile(r"из кэша: (\d+), загружено с CVAT: (\d+)")


def _tag() -> str:
    """Return the run tag every object these tests create is named after."""
    return seeded_project_name().split()[0]


def _run(*argv: str) -> None:
    CliApp().run(list(argv))


def _oracle() -> Any:
    """Return a plain boto3 client on the host-side MinIO endpoint, independent of the product's clients."""
    return boto3.client(
        "s3",
        endpoint_url=os.environ["MINIO_ENDPOINT"],
        aws_access_key_id=os.environ["MINIO_ACCESS_KEY"],
        aws_secret_access_key=os.environ["MINIO_SECRET_KEY"],
        region_name=os.environ.get("MINIO_REGION", "us-east-1"),
    )


def _object(s3: Any, bucket: str, key: str) -> bytes:
    body: bytes = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    return body


def _keys(s3: Any, bucket: str, prefix: str = "") -> list[str]:
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    return [str(item["Key"]) for page in pages for item in page.get("Contents", [])]


def _mirror_prefix(task_id: int) -> str:
    """Return the S3 mirror prefix of a task's annotation entries for a cloud storage without a prefix."""
    return f".cveta2_cache/task_annotations/task_{task_id}/"


def _mirror(s3: Any, bucket: str, task_id: int) -> dict[str, bytes]:
    prefix = _mirror_prefix(task_id)
    return {key.removeprefix(prefix): _object(s3, bucket, key) for key in _keys(s3, bucket, prefix)}


def _drop_objects(s3: Any, bucket: str, keys: list[str]) -> None:
    for key in keys:
        s3.delete_object(Bucket=bucket, Key=key)


def _drop_mirrors(s3: Any, bucket: str, task_ids: list[int]) -> None:
    for task_id in task_ids:
        _drop_objects(s3, bucket, _keys(s3, bucket, _mirror_prefix(task_id)))


def _entries(directory: Path) -> dict[str, bytes]:
    """Return the annotation entry files of one task directory, by name; empty when it is absent."""
    if not directory.is_dir():
        return {}
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir()) if path.is_file()}


def _task_dirs_everywhere(root: Path, project_id: int, task_id: int) -> list[Path]:
    """Every ``task_<T>`` directory of the project under any schema version of *root*."""
    return sorted((root / TASKS_SUBDIR).glob(f"v*/project_{project_id}/task_{task_id}"))


def _image_paths(out: Path) -> list[str]:
    frame = pd.read_csv(out / "dataset.csv")
    return [str(value) for value in frame["image_path"]]


class _Recorder:
    """The product's CVAT adapter and S3 client calls during one command."""

    def __init__(self) -> None:
        self.cvat: list[tuple[str, int]] = []
        self.s3: list[tuple[str, str]] = []
        self.hooks: dict[str, Callable[[int], None]] = {}

    def clear(self) -> None:
        self.cvat.clear()
        self.s3.clear()

    def cvat_args(self, *names: str) -> list[int]:
        return [argument for name, argument in self.cvat if name in names]

    def s3_operations(self, operation: str) -> list[str]:
        """Return the object key of every request of *operation*, in order."""
        return [key for name, key in self.s3 if name == operation]


def _reads_of(recorder: _Recorder, task: int, jobs: set[int]) -> list[str]:
    """Return the annotation reads of one task: task reads by its ID, job reads by its job IDs.

    CVAT numbers tasks and jobs separately, so a task ID may equal a job ID of another task.
    """
    return [
        name
        for name, argument in recorder.cvat
        if (name in _TASK_READS and argument == task) or (name == "get_job_annotations" and argument in jobs)
    ]


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """Count the product's CVAT reads and S3 requests; the calls themselves still run."""
    calls = _Recorder()
    for name in _SPIED:
        original = getattr(SdkCvatApiAdapter, name)

        def spy(
            self: SdkCvatApiAdapter, first: int, *args: Any, _name: str = name, _original: Any = original, **kwargs: Any
        ) -> Any:
            calls.cvat.append((_name, int(first)))
            hook = calls.hooks.get(_name)
            if hook is not None:
                hook(int(first))
            return _original(self, first, *args, **kwargs)

        monkeypatch.setattr(SdkCvatApiAdapter, name, spy)

    def record(model: Any, params: dict[str, Any], **_kwargs: Any) -> None:
        # before-parameter-build passes the API parameters, so ``Key`` is the object key.
        calls.s3.append((str(model.name), str(params.get("Key", ""))))

    for module in (s3_download, s3_task_cache, s3_upload):
        made = module.make_s3_client

        def counting(endpoint_url: str | None = None, _made: Any = made) -> Any:
            client = _made(endpoint_url)
            client.meta.events.register("before-parameter-build.s3", record)
            return client

        monkeypatch.setattr(module, "make_s3_client", counting)
    return calls


@pytest.fixture(autouse=True)
def _live_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the annotation cache on, never prompt, and reach MinIO at its host-side endpoint."""
    monkeypatch.delenv("CVETA2_DISABLE_CACHE", raising=False)
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")
    endpoint = os.environ.get("MINIO_ENDPOINT", "")
    if not endpoint:
        pytest.fail("MINIO_ENDPOINT is not set; live tests run through pytest, whose live_run fixture exports it")

    def host_side(raw: object) -> CloudStorageInfo:
        return parse_cloud_storage(raw).model_copy(update={"endpoint_url": endpoint})

    monkeypatch.setattr("cveta2.adapters.cvat.sdk_adapter.parse_cloud_storage", host_side)


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    handler = logger.add(lambda message: lines.append(message.record["message"]), level="DEBUG")
    try:
        yield lines
    finally:
        logger.remove(handler)


def _configure(tmp_path: Path, personal: Path, projects: dict[str, int]) -> tuple[Path, Path]:
    """Write the personal and the global file with two existing shared cache folders; return the folders."""
    cfg = make_integration_config()
    d1, d2 = tmp_path / "disk01" / "cveta2-cache", tmp_path / "disk02" / "cveta2-cache"
    d1.mkdir(parents=True)
    d2.mkdir(parents=True)
    write_split_config_yaml(
        personal,
        project_ids=projects,
        cvat={
            "host": cfg.host,
            "organization": cfg.organization,
            "username": cfg.username,
            "password": cfg.password,
        },
        global_sections={"cache_folders": [str(d1), str(d2)]},
    )
    return d1, d2


class _OwnProjects:
    """Projects one test creates in the session organization on the seeded cloud storage, removed by ID."""

    def __init__(self, cloud_storage_id: int) -> None:
        self.sdk = _make_sdk_client()
        self._storage = {"location": "cloud_storage", "cloud_storage_id": cloud_storage_id}
        self._owned: list[int] = []

    def create(self, name: str) -> int:
        project = self.sdk.projects.create(
            {
                "name": name,
                "labels": [{"name": "person"}],
                "source_storage": self._storage,
                "target_storage": self._storage,
            }
        )
        self._owned.append(int(project.id))
        return int(project.id)

    def rename(self, project_id: int, name: str) -> None:
        self.sdk.api_client.projects_api.partial_update(
            project_id, patched_project_write_request=cvat_models.PatchedProjectWriteRequest(name=name)
        )

    def remove_all(self) -> None:
        failures: list[str] = []
        try:
            for project_id in reversed(self._owned):
                try:
                    self.sdk.api_client.projects_api.destroy(project_id)
                except Exception as error:  # noqa: BLE001 - every owned project must get its removal attempt
                    failures.append(f"{project_id}: {type(error).__name__}")
        finally:
            self.sdk.close()
        assert not failures, f"projects not removed: {failures}"


@pytest.fixture
def seeded() -> tuple[int, str, CloudStorageInfo, CvatConfig]:
    return _get_project_and_storage()


@pytest.fixture
def own_projects(seeded: tuple[int, str, CloudStorageInfo, CvatConfig]) -> Iterator[_OwnProjects]:
    owned = _OwnProjects(seeded[2].id)
    try:
        yield owned
    finally:
        owned.remove_all()


def _job_ids(cfg: CvatConfig, task_id: int) -> set[int]:
    with CvatClient(cfg) as client:
        return {job.id for job in client.api.get_task_jobs(task_id)}


def _set_jobs(task_id: int, *, stage: str, state: str) -> None:
    """Move every job of *task_id* with one PATCH each, past cveta2, as another CVAT client would."""
    sdk = _make_sdk_client()
    try:
        for job in get_paginated_collection(sdk.api_client.jobs_api.list_endpoint, task_id=task_id):
            sdk.api_client.jobs_api.partial_update(
                int(job.id),
                patched_job_write_request=cvat_models.PatchedJobWriteRequest(
                    stage=cvat_models.JobStage(stage), state=cvat_models.OperationStatus(state)
                ),
            )
    finally:
        sdk.close()


def _counters(lines: list[str]) -> tuple[int, int]:
    """Return the task counters of the last fetch: served from the cache, read from CVAT."""
    found = [match for line in lines if (match := _COUNTERS.search(line))]
    assert found, "the fetch logged no task counters"
    return int(found[-1].group(1)), int(found[-1].group(2))


def test_fetch_task_keeps_images_and_entries_in_both_folders(  # noqa: PLR0915 - one owned pair of tasks through five runs
    tmp_path: Path,
    isolated_config_path: Path,
    seeded: tuple[int, str, CloudStorageInfo, CvatConfig],
    recorder: _Recorder,
    log_lines: list[str],
) -> None:
    project_id, project_name, cs_info, cfg = seeded
    s3 = _oracle()
    tasks: list[int] = []
    try:
        for index in (1, 2):
            name = f"{_tag()} shared-cache-{index}"
            # One at a time, so a failure still leaves the earlier task to the cleanup below.
            tasks.append(_two_job_task_with_boxes(cfg, project_id, cs_info.id, name))
        first, second = tasks
        jobs = {task: _job_ids(cfg, task) for task in tasks}
        d1, d2 = _configure(tmp_path, isolated_config_path, {project_name: project_id})
        images = project_images_relpath(cfg.organization or "", project_name, project_id)
        entries = project_tasks_relpath(project_id)
        frames = IMAGE_NAMES[:4]

        def fetch(out: str) -> Path:
            recorder.clear()
            log_lines.clear()
            _run("fetch-task", "-p", str(project_id), "-t", str(first), str(second), "-o", str(tmp_path / out))
            return tmp_path / out

        out = fetch("out1")
        # Positive control for the zero-request checks below: the spy sees the first run's downloads.
        assert set(frames) <= set(recorder.s3_operations("GetObject")), "the first run downloads every frame from S3"
        for frame in frames:
            body = _object(s3, cs_info.bucket, frame)
            for root in (d1, d2):
                assert (root / images / frame).read_bytes() == body, f"{frame} in {root}"
        for task in tasks:
            saved = _entries(d1 / entries / f"task_{task}")
            assert saved, f"no entries for task {task}"
            assert _entries(d2 / entries / f"task_{task}") == saved
            assert _mirror(s3, cs_info.bucket, task) == saved
        paths = _image_paths(out)
        assert paths
        assert all(path.startswith(f"{d1 / images}/") for path in paths)

        # Second run: everything is in the folders; neither CVAT annotations nor S3 objects are read.
        fetch("out2")
        assert recorder.cvat_args(*_ANNOTATION_READS) == []
        assert recorder.s3_operations("GetObject") == []
        assert _counters(log_lines) == (2, 0)

        # One image gone from d2: it comes back from d1, not from S3.
        (d2 / images / frames[1]).unlink()
        fetch("out3")
        assert (d2 / images / frames[1]).read_bytes() == (d1 / images / frames[1]).read_bytes()
        assert recorder.s3_operations("GetObject") == []

        # A real change of the first task through a task subcommand drops its entries everywhere.
        planted = d1 / project_tasks_relpath(project_id, 5) / f"task_{first}"
        planted.mkdir(parents=True)
        (planted / "job_1.json").write_text("{}", encoding="utf-8")
        kept = {root: _entries(root / entries / f"task_{second}") for root in (d1, d2)}
        kept_mirror = _mirror(s3, cs_info.bucket, second)
        _run("task", "status", "-p", str(project_id), "-t", str(first), "--stage", "annotation", "--state", "new")
        for root in (d1, d2):
            assert _task_dirs_everywhere(root, project_id, first) == [], f"entries of task {first} left in {root}"
            assert _entries(root / entries / f"task_{second}") == kept[root]
        assert _mirror(s3, cs_info.bucket, first) == {}
        assert _mirror(s3, cs_info.bucket, second) == kept_mirror
        fetch("out4")
        assert _reads_of(recorder, first, jobs[first]), "the changed task must be read from CVAT"
        assert _reads_of(recorder, second, jobs[second]) == [], "the unchanged task must come from the folders"
        assert _counters(log_lines) == (1, 1)

        # d1 is gone (an unmounted disk): the run warns, leaves it absent and serves everything from d2.
        shutil.rmtree(d1)
        out = fetch("out5")
        assert any(f"Общий каталог кэша {d1} недоступен (нет каталога)" in line for line in log_lines)
        assert not d1.exists()
        assert recorder.s3_operations("GetObject") == []
        assert _reads_of(recorder, second, jobs[second]) == []
        paths = _image_paths(out)
        assert paths
        assert all(path.startswith(f"{d2 / images}/") for path in paths)
    finally:
        # A task whose creation failed after the task existed is found by its name.
        owned = set(tasks)
        errors: list[str] = []
        try:
            with CvatClient(cfg) as client:
                prefix = f"{_tag()} shared-cache-"
                owned |= {task.id for task in client.list_project_tasks(project_id) if task.name.startswith(prefix)}
                for task in sorted(owned):
                    try:
                        client.delete_task(task)
                    except Exception as error:  # noqa: BLE001 - every owned task must get its removal attempt
                        errors.append(f"{task}: {type(error).__name__}")
        finally:
            _drop_mirrors(s3, cs_info.bucket, sorted(owned))
        assert not errors, f"tasks not removed from the seeded project: {errors}"


def test_promotion_clears_entries_before_the_first_job_change(
    tmp_path: Path,
    isolated_config_path: Path,
    seeded: tuple[int, str, CloudStorageInfo, CvatConfig],
    own_projects: _OwnProjects,
    recorder: _Recorder,
) -> None:
    _seeded_id, _seeded_name, cs_info, cfg = seeded
    s3 = _oracle()
    name = f"{_tag()} skip-validation-cache"
    project_id = own_projects.create(name)
    tasks: list[int] = []
    try:
        tasks.append(_two_job_task_with_boxes(cfg, project_id, cs_info.id, f"{_tag()} accepted"))
        task = tasks[0]
        d1, d2 = _configure(tmp_path, isolated_config_path, {name: project_id})
        images = project_images_relpath(cfg.organization or "", name, project_id)
        directory = project_tasks_relpath(project_id) / f"task_{task}"
        _run("fetch", "-p", str(project_id), "--no-skip-validation", "-o", str(tmp_path / "out1"))
        draft = yaml.safe_load((tmp_path / "out1" / "dataset.yaml").read_text(encoding="utf-8"))
        assert draft["images"]["local_root"] == [str(d1 / images), str(d2 / images)]
        old = _entries(d1 / directory)
        assert old
        assert _entries(d2 / directory) == old
        assert _mirror(s3, cs_info.bucket, task) == old, "the first fetch mirrors the entries to S3"

        # Another client moves the jobs back: the entries stay, and cveta2 never invalidated them.
        _set_jobs(task, stage="annotation", state="completed")
        assert _entries(d1 / directory) == old
        seen: list[tuple[bool, bool, int]] = []
        recorder.hooks["update_job"] = lambda _job: seen.append(
            ((d1 / directory).exists(), (d2 / directory).exists(), len(_mirror(s3, cs_info.bucket, task)))
        )
        recorder.clear()
        # No flag: promotion is the default of a full fetch.
        _run("fetch", "-p", str(project_id), "-o", str(tmp_path / "out2"))
        # Counted outside the assert: a failure would print ``cfg`` and its password.
        expected_jobs = len(_job_ids(cfg, task))
        assert len(recorder.cvat_args("update_job")) == expected_jobs
        assert seen
        assert seen[0] == (False, False, 0), "the old entries must be gone before the first job change"
        new = _entries(d1 / directory)
        assert new
        assert _entries(d2 / directory) == new
        assert new != old
        assert _mirror(s3, cs_info.bucket, task) == new
    finally:
        _drop_mirrors(s3, cs_info.bucket, tasks)


def test_upload_finds_images_in_a_folder_and_s3_sync_fills_both(
    tmp_path: Path,
    isolated_config_path: Path,
    seeded: tuple[int, str, CloudStorageInfo, CvatConfig],
    own_projects: _OwnProjects,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeded_id, _seeded_name, cs_info, cfg = seeded
    s3 = _oracle()
    tag = _tag()
    name = f"{tag} upload-cache"
    project_id = own_projects.create(name)
    sources = {f"{tag}-upload-{index}.jpg": COCO8_IMAGES_DIR / "train" / IMAGE_NAMES[index] for index in (0, 1)}
    created: list[int] = []
    try:
        d1, d2 = _configure(tmp_path, isolated_config_path, {name: project_id})
        images = project_images_relpath(cfg.organization or "", name, project_id)
        (d1 / images).mkdir(parents=True)
        for image_name, source in sources.items():
            shutil.copyfile(source, d1 / images / image_name)
        dataset = tmp_path / "dataset.csv"
        pd.DataFrame(
            [
                {
                    "image_name": image_name,
                    "instance_label": "person",
                    "instance_shape": "box",
                    "bbox_x_tl": 10.0,
                    "bbox_y_tl": 20.0,
                    "bbox_x_br": 110.0,
                    "bbox_y_br": 120.0,
                }
                for image_name in sources
            ]
        ).to_csv(dataset, index=False, encoding="utf-8")
        task_name = f"{tag} uploaded"
        _run("upload", "-p", str(project_id), "-d", str(dataset), "--name", task_name, "--labels", "person")

        with CvatClient(cfg) as client:
            created.extend(task.id for task in client.list_project_tasks(project_id) if task.name == task_name)
        assert len(created) == 1
        listed = _keys(s3, cs_info.bucket)
        keys = {image_name: [key for key in listed if key.endswith(f"/{image_name}")] for image_name in sources}
        for image_name, found in keys.items():
            assert len(found) == 1, f"{image_name} must be uploaded once, under a month folder"
            assert _object(s3, cs_info.bucket, found[0]) == (d1 / images / image_name).read_bytes()

        _run("s3-sync", "-p", str(project_id))
        known = [key for found in keys.values() for key in found] + [IMAGE_NAMES[0]]
        for key in known:
            body = _object(s3, cs_info.bucket, key)
            for root in (d1, d2):
                assert (root / images / key).read_bytes() == body, f"{key} in {root}"

        logins: list[str] = []

        def recording(**kwargs: Any) -> Any:
            logins.append(str(kwargs.get("host")))
            return make_client(**kwargs)

        monkeypatch.setattr("cveta2.adapters.cvat.connection.make_client", recording)
        with pytest.raises(SystemExit) as refused:
            _run("s3-sync")
        assert "--project" in str(refused.value.code)
        assert logins == [], "s3-sync without --project stops before it opens a client"
    finally:
        # Found by name in the bucket, so the objects go even when the upload failed after storing them.
        mine = [key for key in _keys(s3, cs_info.bucket) if key.rsplit("/", 1)[-1] in sources]
        _drop_objects(s3, cs_info.bucket, mine)
        _drop_mirrors(s3, cs_info.bucket, created)


def test_a_renamed_project_gets_a_new_directory(
    tmp_path: Path,
    isolated_config_path: Path,
    seeded: tuple[int, str, CloudStorageInfo, CvatConfig],
    own_projects: _OwnProjects,
) -> None:
    _seeded_id, _seeded_name, cs_info, cfg = seeded
    s3 = _oracle()
    organization = cfg.organization or ""
    before = f"{_tag()} rename-before"
    after = f"{_tag()} Проект с пробелом/и слэшем"
    project_id = own_projects.create(before)
    tasks: list[int] = []
    try:
        tasks.append(_two_job_task_with_boxes(cfg, project_id, cs_info.id, f"{_tag()} renamed"))
        d1, d2 = _configure(tmp_path, isolated_config_path, {before: project_id})
        old = project_images_relpath(organization, before, project_id)
        new = project_images_relpath(organization, after, project_id)
        assert old.parts[1] == new.parts[1] == organization
        # Independent of the product's encoder: only %, /, \ and NUL are encoded, then ``.<ID>`` follows.
        assert old.parts[2] == f"{before}.{project_id}"
        assert new.parts[2] == f"{after.replace('/', '%2F')}.{project_id}"
        frames = IMAGE_NAMES[:4]
        _run("fetch", "-p", str(project_id), "--no-skip-validation", "-o", str(tmp_path / "out1"))
        for root in (d1, d2):
            assert sorted(path.name for path in (root / old).iterdir()) == sorted(frames)
        assert all(path.startswith(f"{d1 / old}/") for path in _image_paths(tmp_path / "out1"))

        own_projects.rename(project_id, after)
        # A name with "/" would read as ORG/PROJECT, so the project is named by its ID.
        _run("fetch", "-p", str(project_id), "--no-skip-validation", "-o", str(tmp_path / "out2"))
        for root in (d1, d2):
            assert sorted(path.name for path in (root / new).iterdir()) == sorted(frames)
            assert sorted(path.name for path in (root / old).iterdir()) == sorted(frames), "the old directory stays"
        paths = _image_paths(tmp_path / "out2")
        assert paths
        assert all(path.startswith(f"{d1 / new}/") for path in paths)
    finally:
        _drop_mirrors(s3, cs_info.bucket, tasks)
