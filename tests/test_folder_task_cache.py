"""Tests for the annotation cache kept in every shared cache folder."""

from __future__ import annotations

import errno
import functools
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, override

import pytest

from cveta2.adapters.files.cache_folders import SharedCacheFolders, read_file_below
from cveta2.adapters.s3.folder_task_cache import FolderTaskCache
from cveta2.adapters.s3.task_cache import S3CacheBackend
from cveta2.application.ports.cache import TaskMeta
from cveta2.application.ports.dtos import RawDataMeta, RawFrame
from cveta2.domain.cache import CACHE_SCHEMA_VERSION
from tests.fixtures.fake_s3 import FakeS3Client
from tests.helpers import make_task, output_tree
from tests.test_task_cache import _entry_bytes, _job, _scope, _shapes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cveta2.application.ports.cache import TaskCache
    from cveta2.domain.models import TaskInfo

PROJECT_ID = 3

_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
_NEEDS_DIR_FD = pytest.mark.skipif(
    not {os.mkdir, os.open, os.rename, os.unlink} <= os.supports_dir_fd
    or not hasattr(os, "O_NOFOLLOW")
    or not shutil.rmtree.avoids_symlink_attacks,
    reason="needs directory descriptors",
)
_S3_PREFIX = "bucket/prefix/.cveta2_cache/task_annotations"


def entry(root: Path, task_id: int, label: str = "job_1", version: int = CACHE_SCHEMA_VERSION) -> Path:
    """Path of one annotation entry inside a shared cache folder."""
    return root / f"task_annotations/v{version}/project_{PROJECT_ID}/task_{task_id}/{label}.json"


def _roots(tmp_path: Path, *names: str) -> list[Path]:
    roots = [tmp_path / name for name in names]
    for root in roots:
        root.mkdir()
    return roots


def _seed(path: Path, data: bytes) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _cache(*roots: Path, s3: S3CacheBackend | None = None) -> FolderTaskCache:
    return FolderTaskCache(SharedCacheFolders(list(roots)), PROJECT_ID, s3)


class _RecordingFolders(SharedCacheFolders):
    """The folder set of a run that also keeps what each reported error was doing."""

    def __init__(self, roots: Sequence[Path]) -> None:
        super().__init__(roots)
        self.actions: list[str] = []

    @override
    def record_error(
        self,
        root: Path,
        error: OSError,
        directory: Path,
        *,
        stale: bool = False,
        action: Literal["write", "read"] = "write",
    ) -> None:
        self.actions.append(action)
        super().record_error(root, error, directory, stale=stale, action=action)


def _older(task: TaskInfo) -> TaskInfo:
    """Return the task as an entry cached before its last change saw it."""
    return task.model_copy(update={"updated_date": "2025-12-31T00:00:00+00:00"})


def test_first_valid_entry_wins_in_list_order(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(task, shapes=_shapes(1)))
    b_bytes = _seed(entry(b, task.id), _entry_bytes(task, shapes=_shapes(2)))
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes(1)
    assert entry(b, task.id).read_bytes() == b_bytes


def test_mismatching_entry_is_skipped_and_overwritten_by_back_fill(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(_older(task), shapes=_shapes(1)))
    _seed(entry(b, task.id), _entry_bytes(task, shapes=_shapes(2)))
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes(2)
    assert entry(a, task.id).read_bytes() == entry(b, task.id).read_bytes()


def test_hit_back_fills_folders_missing_or_invalid(tmp_path: Path) -> None:
    a, b, c = _roots(tmp_path, "a", "b", "c")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(task))
    _seed(entry(c, task.id), b"{not json")
    cache = _cache(a, b, c)

    cache.get(task, _scope(1))

    assert entry(b, task.id).read_bytes() == entry(a, task.id).read_bytes()
    assert entry(c, task.id).read_bytes() == entry(a, task.id).read_bytes()


def test_s3_hit_back_fills_every_writable_folder_without_writing_s3(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    data = _entry_bytes(task)
    s3_client = FakeS3Client({f"{_S3_PREFIX}/task_1/job_1.json": data})
    cache = _cache(a, b, s3=S3CacheBackend(s3_client, "bucket", "prefix"))

    assert cache.get(task, _scope(1)) == _shapes()
    assert entry(a, task.id).exists()
    assert entry(b, task.id).exists()
    assert entry(a, task.id).read_bytes() == data
    assert s3_client.put_calls == []


def test_folder_hit_never_contacts_s3(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(task))
    s3_client = FakeS3Client()
    cache = _cache(a, b, s3=S3CacheBackend(s3_client, "bucket", "prefix"))

    assert cache.get(task, _scope(1)) == _shapes()
    assert s3_client.get_calls == []
    assert s3_client.put_calls == []


def test_put_writes_every_writable_folder_then_s3(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    meta = TaskMeta(data_meta=RawDataMeta([RawFrame("a.jpg", 20, 20)]), issues=[])
    s3_client = FakeS3Client()
    cache = _cache(a, b, s3=S3CacheBackend(s3_client, "bucket", "prefix"))

    cache.put(task, _scope(1), _shapes())
    cache.put_meta(task, [_job(1)], meta)

    for root in (a, b):
        assert sorted(p.name for p in entry(root, task.id).parent.iterdir()) == ["job_1.json", "meta.json"]
    assert len([k for k in s3_client.put_calls if k.endswith(("job_1.json", "meta.json"))]) == 2
    assert cache.get(task, _scope(1)) == _shapes()
    assert cache.get_meta(task, [_job(1)]) == meta
    assert s3_client.delete_calls == [f"{_S3_PREFIX}/task_1.json"]


def test_read_never_deletes_entries_in_shared_folders(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    for root in (a, b):
        _seed(entry(root, task.id), _entry_bytes(_older(task)))
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) is None
    assert entry(a, task.id).exists()
    assert entry(b, task.id).exists()


def test_keep_only_runs_inside_own_version_subtree(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    for root in (a, b):
        _seed(entry(root, task.id), _entry_bytes(task))
        _seed(entry(root, task.id, "meta"), b"{}")
        _seed(entry(root, task.id, "job_9"), b"{}")
        _seed(entry(root, task.id, "job_9", version=5), b"{}")
    cache = _cache(a, b)

    cache.keep_only(task.id, [_scope(1)])

    for root in (a, b):
        assert not entry(root, task.id, "job_9").exists()
        assert entry(root, task.id, "job_9", version=5).exists()
        assert entry(root, task.id).exists()
        assert entry(root, task.id, "meta").exists()


def test_keep_only_leaves_a_symlinked_entry_and_its_target(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    task = make_task(1)
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"{}")
    entry(a, task.id, "job_9").parent.mkdir(parents=True)
    entry(a, task.id, "job_9").symlink_to(outside)
    cache = _cache(a)

    cache.keep_only(task.id, [_scope(1)])

    assert entry(a, task.id, "job_9").is_symlink()
    assert outside.read_bytes() == b"{}"


def test_two_schema_versions_side_by_side(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    task = make_task(1)
    _seed(entry(a, task.id, version=7), _entry_bytes(task, schema_version=7))
    cache = _cache(a)

    cache.get(task, _scope(1))
    cache.put(task, _scope(1), _shapes())
    cache.keep_only(task.id, [])

    assert entry(a, task.id, version=7).read_bytes() == _entry_bytes(task, schema_version=7)


def test_prune_and_legacy_cleanup_touch_no_shared_folder(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    for root in (a, b):
        _seed(entry(root, task.id), _entry_bytes(task))
        _seed(entry(root, task.id).parent.with_suffix(".json"), b"{}")
    cache = _cache(a, b)
    before = (output_tree(a), output_tree(b))

    assert cache.prune(set()) == 0
    assert cache.remove_legacy_entries() == 0
    assert (output_tree(a), output_tree(b)) == before


@_SKIP_ROOT
def test_read_only_folder_serves_reads_and_is_not_written(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(task))
    a.chmod(0o555)
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes()
    assert entry(b, task.id).exists()
    before = output_tree(a)
    cache.put(task, _scope(1), _shapes(9))
    assert output_tree(a) == before


@_SKIP_ROOT
def test_unreadable_entry_is_skipped_with_one_warning(tmp_path: Path, capture_logs: list[str]) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    a_bytes = _seed(entry(a, task.id), _entry_bytes(task, shapes=_shapes(1)))
    entry(a, task.id).chmod(0o000)
    _seed(entry(b, task.id), _entry_bytes(task, shapes=_shapes(2)))
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes(2)
    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    assert "PermissionError" in warnings[0]
    # The back-fill leaves a folder alone whose entry it could not read.
    entry(a, task.id).chmod(0o644)
    assert entry(a, task.id).read_bytes() == a_bytes
    assert a_bytes != entry(b, task.id).read_bytes()


def test_symlinked_entry_is_never_read(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    outside_bytes = _seed(tmp_path / "outside.json", _entry_bytes(task, shapes=_shapes(9)))
    entry(a, task.id).parent.mkdir(parents=True)
    entry(a, task.id).symlink_to(tmp_path / "outside.json")
    _seed(entry(b, task.id), _entry_bytes(task, shapes=_shapes(2)))
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes(2)
    assert entry(a, task.id).is_symlink()
    assert (tmp_path / "outside.json").read_bytes() == outside_bytes


def test_back_fill_never_follows_a_symlinked_entry_in_a_later_folder(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(task, shapes=_shapes(1)))
    outside_bytes = _seed(tmp_path / "outside.json", b"{not json")
    entry(b, task.id).parent.mkdir(parents=True)
    entry(b, task.id).symlink_to(tmp_path / "outside.json")
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes(1)
    assert entry(b, task.id).is_symlink()
    assert (tmp_path / "outside.json").read_bytes() == outside_bytes


def test_a_failed_write_never_raises_and_keeps_the_other_folders(tmp_path: Path, capture_logs: list[str]) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    (a / "task_annotations").write_bytes(b"a file where a directory belongs")
    cache = _cache(a, b)

    cache.put(task, _scope(1), _shapes())

    assert entry(b, task.id).exists()
    assert len([m for m in capture_logs if str(a) in m]) == 1


def _seed_task(root: Path, task_id: int = 1) -> None:
    """Put one entry of the task under this version and under an older one."""
    _seed(entry(root, task_id), b"{}")
    _seed(entry(root, task_id, version=5), b"{}")


def test_invalidate_removes_task_from_every_folder_and_version_subtree(tmp_path: Path) -> None:
    a, b = _roots(tmp_path, "a", "b")
    for root in (a, b):
        _seed_task(root)
        _seed(entry(root, 2), b"{}")
        _seed(entry(root, 1).parent.parent.parent / f"project_{PROJECT_ID + 1}" / "task_1" / "job_1.json", b"{}")
    cache = _cache(a, b)

    cache.invalidate(1)

    for root in (a, b):
        assert not entry(root, 1).parent.exists()
        assert not entry(root, 1, version=5).parent.exists()
        assert entry(root, 2).exists()
        assert (entry(root, 1).parent.parent.parent / f"project_{PROJECT_ID + 1}" / "task_1" / "job_1.json").exists()


def test_invalidate_never_follows_a_symlinked_version_directory(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    outside = tmp_path / "outside"
    (outside / f"project_{PROJECT_ID}" / "task_1").mkdir(parents=True)
    (outside / f"project_{PROJECT_ID}" / "task_1" / "job_1.json").write_bytes(b"{}")
    (a / "task_annotations").mkdir(parents=True)
    (a / "task_annotations" / "v5").symlink_to(outside, target_is_directory=True)
    cache = _cache(a)

    cache.invalidate(1)

    assert (outside / f"project_{PROJECT_ID}" / "task_1" / "job_1.json").exists()
    assert (a / "task_annotations" / "v5").is_symlink()


@pytest.mark.parametrize("strict", [False, True])
def test_invalidate_never_follows_a_symlinked_task_directory(tmp_path: Path, *, strict: bool) -> None:
    (a,) = _roots(tmp_path, "a")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "job_1.json").write_bytes(b"{}")
    entry(a, 1).parent.parent.mkdir(parents=True)
    entry(a, 1).parent.symlink_to(outside, target_is_directory=True)
    cache = _cache(a)

    cache.invalidate(1, strict=strict)

    assert (outside / "job_1.json").exists()
    assert entry(a, 1).parent.is_symlink()


def test_invalidate_clears_s3_after_folders(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed_task(a)
    s3_client = FakeS3Client({f"{_S3_PREFIX}/task_1/job_1.json": b"{}", f"{_S3_PREFIX}/task_12/job_1.json": b"{}"})
    cache = _cache(a, s3=S3CacheBackend(s3_client, "bucket", "prefix"))

    cache.invalidate(1)

    assert any("task_1/job_1.json" in key for key in s3_client.delete_calls)
    assert f"{_S3_PREFIX}/task_12/job_1.json" in s3_client.objects
    assert not entry(a, 1).exists()


@_SKIP_ROOT
def test_invalidate_never_raises_on_a_read_only_folder(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    cache = _cache(a)
    for directory in (a, *(parent for parent in entry(a, 1).parents if parent.is_relative_to(a))):
        directory.chmod(0o555)

    cache.invalidate(1)

    assert entry(a, 1).exists()


def test_strict_invalidation_warns_stale_and_continues_for_unavailable_folder(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    (a,) = _roots(tmp_path, "a")
    b = tmp_path / "b"
    _seed_task(a)
    cache = _cache(a, b)

    cache.invalidate(1, strict=True)

    assert not entry(a, 1).exists()
    assert len([m for m in capture_logs if str(b) in m and "fetch --force" in m]) == 1


def test_strict_invalidation_retries_a_concurrent_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    cache = _cache(a)
    real = shutil.rmtree
    calls: list[Path] = []

    def flaky(path: Path) -> None:
        calls.append(Path(path))
        if len(calls) == 1:
            raise OSError(errno.ENOTEMPTY, "busy")
        real(path)

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", flaky)

    cache.invalidate(1, strict=True)

    assert not entry(a, 1).exists()
    assert len(calls) >= 2


def test_strict_invalidation_gives_up_after_the_attempt_limit_when_entries_remain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    cache = _cache(a)
    calls: list[Path] = []

    def busy(path: Path) -> None:
        calls.append(Path(path))
        raise OSError(errno.ENOTEMPTY, "busy")

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", busy)

    with pytest.raises(OSError, match="busy") as caught:
        cache.invalidate(1, strict=True)

    assert caught.value.errno == errno.ENOTEMPTY
    assert calls == [entry(a, 1).parent] * 3


def test_strict_invalidation_is_done_when_no_entry_remains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    cache = _cache(a)

    def leaves_the_directory(path: Path) -> None:
        for item in Path(path).iterdir():
            item.unlink()
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", leaves_the_directory)

    cache.invalidate(1, strict=True)

    assert list(entry(a, 1).parent.iterdir()) == []


def test_strict_invalidation_stops_when_entries_remain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    s3_client = FakeS3Client({f"{_S3_PREFIX}/task_1/job_1.json": b"{}"})
    cache = _cache(a, s3=S3CacheBackend(s3_client, "bucket", "prefix"))

    def denied(_path: Path) -> None:
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", denied)

    with pytest.raises(OSError, match="denied"):
        cache.invalidate(1, strict=True)

    assert entry(a, 1).exists()


def test_strict_invalidation_disables_folder_on_folder_level_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    a, b = _roots(tmp_path, "a", "b")
    for root in (a, b):
        _seed_task(root)
    folders = SharedCacheFolders([a, b])
    cache = FolderTaskCache(folders, PROJECT_ID)
    real = shutil.rmtree

    def read_only_disk(path: Path) -> None:
        if Path(path).is_relative_to(a):
            raise OSError(errno.EROFS, "read-only file system")
        real(path)

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", read_only_disk)

    cache.invalidate(1, strict=True)

    assert a not in folders.writable()
    assert len([m for m in capture_logs if str(a) in m and "fetch --force" in m]) == 1
    assert not entry(b, 1).parent.exists()
    assert not entry(b, 1, version=5).parent.exists()


def test_strict_invalidation_tries_a_folder_disabled_earlier(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    folders = SharedCacheFolders([a])
    cache = FolderTaskCache(folders, PROJECT_ID)
    folders.record_error(a, OSError(errno.EIO, "x"), a)

    cache.invalidate(1, strict=True)

    assert not entry(a, 1).exists()


def test_folder_task_cache_satisfies_the_task_cache_port(tmp_path: Path) -> None:
    port: TaskCache = FolderTaskCache(SharedCacheFolders([tmp_path]), PROJECT_ID)
    assert port.prune(set()) == 0


@pytest.mark.parametrize("strict", [False, True])
def test_invalidate_warns_and_goes_on_when_the_annotation_directory_is_a_symlink(
    tmp_path: Path, capture_logs: list[str], *, strict: bool
) -> None:
    a, b = _roots(tmp_path, "a", "b")
    outside = tmp_path / "outside"
    planted = outside / f"v{CACHE_SCHEMA_VERSION}" / f"project_{PROJECT_ID}" / "task_1" / "job_1.json"
    _seed(planted, b"{}")
    (a / "task_annotations").symlink_to(outside, target_is_directory=True)
    _seed(entry(b, 1), b"{}")
    cache = _cache(a, b)

    cache.invalidate(1, strict=strict)

    assert planted.read_bytes() == b"{}"
    assert (a / "task_annotations").is_symlink()
    assert not entry(b, 1).exists()
    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    # The level is named as the place the task's entries were left in, with what to do about it.
    assert str(a / "task_annotations") in warnings[0]
    assert "не удалены" in warnings[0]
    assert "fetch --force" in warnings[0]


@_SKIP_ROOT
@pytest.mark.parametrize(("version", "mode"), [(CACHE_SCHEMA_VERSION, 0o311), (5, 0o000)])
def test_strict_invalidation_stops_when_a_version_level_cannot_be_listed(
    tmp_path: Path, *, version: int, mode: int
) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed_task(a)
    cache = _cache(a)
    level = a / "task_annotations" / f"v{version}"
    level.chmod(mode)

    try:
        with pytest.raises(PermissionError) as caught:
            cache.invalidate(1, strict=True)
    finally:
        level.chmod(0o755)

    assert str(level) in str(caught.value)
    assert entry(a, 1).exists()
    assert entry(a, 1, version=5).exists()


@_SKIP_ROOT
def test_strict_invalidation_names_the_task_directory_it_could_not_remove(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    cache = _cache(a)
    task_dir = entry(a, 1).parent
    task_dir.chmod(0o555)

    try:
        with pytest.raises(PermissionError) as caught:
            cache.invalidate(1, strict=True)
    finally:
        task_dir.chmod(0o755)

    assert caught.value.errno == errno.EACCES
    assert str(task_dir) in str(caught.value)
    assert entry(a, 1).exists()


def test_invalidation_warns_stale_when_the_folder_fails_while_entries_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    a, b = _roots(tmp_path, "a", "b")
    for root in (a, b):
        _seed(entry(root, 1), b"{}")
    folders = SharedCacheFolders([a, b])
    cache = FolderTaskCache(folders, PROJECT_ID)

    def read_only_disk(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(errno.EROFS, "read-only file system")

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", read_only_disk)

    cache.invalidate(1)

    assert entry(a, 1).exists()
    assert folders.writable() == ()
    for root in (a, b):
        warnings = [m for m in capture_logs if str(root) in m]
        assert len(warnings) == 1
        assert "fetch --force" in warnings[0]


@_SKIP_ROOT
def test_invalidation_warns_that_entries_stay_in_a_task_directory_it_cannot_change(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    a, b = _roots(tmp_path, "a", "b")
    for root in (a, b):
        _seed(entry(root, 1), b"{}")
    folders = SharedCacheFolders([a, b])
    cache = FolderTaskCache(folders, PROJECT_ID)
    task_dir = entry(b, 1).parent
    task_dir.chmod(0o555)

    try:
        cache.invalidate(1)
    finally:
        task_dir.chmod(0o755)

    assert not entry(a, 1).exists()
    assert entry(b, 1).exists()
    assert folders.writable() == (a, b)
    warnings = [m for m in capture_logs if str(b) in m]
    assert len(warnings) == 1
    assert str(task_dir) in warnings[0]
    assert "не удалены" in warnings[0]
    assert "fetch --force" in warnings[0]
    assert "используется дальше" not in warnings[0]


@_SKIP_ROOT
def test_invalidation_clears_the_versions_it_can_list_and_warns_about_the_other(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed_task(a)
    cache = _cache(a)
    closed = a / "task_annotations" / "v5"
    closed.chmod(0o000)

    try:
        cache.invalidate(1)
    finally:
        closed.chmod(0o755)

    assert not entry(a, 1).exists()
    assert entry(a, 1, version=5).exists()
    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    assert str(closed) in warnings[0]
    assert "не удалены" in warnings[0]
    assert "fetch --force" in warnings[0]


@_NEEDS_DIR_FD
@pytest.mark.parametrize("strict", [False, True])
def test_invalidation_warns_when_a_level_became_a_link_before_the_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], *, strict: bool
) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    outside, outside_entries = _outside_entries(tmp_path)
    cache = _cache(a)
    real_task_dirs = FolderTaskCache._task_dirs
    swapped: list[Path] = []

    def listed_then_swapped(
        self: FolderTaskCache, root: Path, task_id: int, skipped: list[OSError] | None = None
    ) -> list[Path]:
        found = real_task_dirs(self, root, task_id, skipped)
        if not swapped:
            swapped.append(_swap_project_level_for_a_link(a, outside))
        return found

    monkeypatch.setattr(FolderTaskCache, "_task_dirs", listed_then_swapped)

    cache.invalidate(1, strict=strict)

    assert [path.read_bytes() for path in outside_entries] == [b"{}", b"{}"]
    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    assert str(entry(a, 1).parent) in warnings[0]
    assert "не удалены" in warnings[0]
    assert "fetch --force" in warnings[0]


def test_invalidate_disables_a_folder_whose_root_is_gone(tmp_path: Path, capture_logs: list[str]) -> None:
    a, b = _roots(tmp_path, "a", "b")
    _seed(entry(a, 1), b"{}")
    folders = SharedCacheFolders([a, b])
    cache = FolderTaskCache(folders, PROJECT_ID)
    a.rename(tmp_path / "unmounted")

    cache.invalidate(1)
    cache.invalidate(2)

    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    assert "fetch --force" in warnings[0]
    assert a not in folders.writable()
    assert folders.writable() == (b,)
    assert [m for m in capture_logs if str(b) in m] == []


def test_folder_level_read_error_disables_the_folder_with_one_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    a, b = _roots(tmp_path, "a", "b")
    tasks = [make_task(1), make_task(2)]
    for task in tasks:
        _seed(entry(b, task.id, f"job_{task.id}"), _entry_bytes(task, shapes=_shapes(2)))
    folders = SharedCacheFolders([a, b])
    cache = FolderTaskCache(folders, PROJECT_ID)

    def failing_disk(root: Path, path: Path) -> bytes:
        if root == a:
            raise OSError(errno.EIO, "input/output error")
        return read_file_below(root, path)

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.read_file_below", failing_disk)

    for task in tasks:
        assert cache.get(task, _scope(task.id)) == _shapes(2)

    assert folders.readable() == (b,)
    assert folders.writable() == (b,)
    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    assert "OSError" in warnings[0]
    assert output_tree(a) == {}


def test_entry_read_error_is_reported_as_a_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (a,) = _roots(tmp_path, "a")
    task = make_task(1)
    folders = _RecordingFolders([a])
    cache = FolderTaskCache(folders, PROJECT_ID)

    def failing_disk(_root: Path, _path: Path) -> bytes:
        raise OSError(errno.EIO, "input/output error")

    monkeypatch.setattr("cveta2.adapters.s3.folder_task_cache.read_file_below", failing_disk)

    assert cache.get(task, _scope(1)) is None
    assert folders.actions == ["read"]


def test_entry_write_error_is_reported_as_a_write(tmp_path: Path) -> None:
    (a,) = _roots(tmp_path, "a")
    (a / "task_annotations").write_bytes(b"a file where a directory belongs")
    folders = _RecordingFolders([a])

    FolderTaskCache(folders, PROJECT_ID).put(make_task(1), _scope(1), _shapes())

    assert folders.actions == ["write"]


@_SKIP_ROOT
@pytest.mark.parametrize(("mode", "fragment"), [(0o311, "не удалось прочитать"), (0o555, "не удалось записать в")])
def test_keep_only_reports_a_failed_listing_as_a_read_and_a_failed_removal_as_a_write(
    tmp_path: Path, capture_logs: list[str], *, mode: int, fragment: str
) -> None:
    (a,) = _roots(tmp_path, "a")
    task = make_task(1)
    _seed(entry(a, task.id, "job_9"), b"{}")
    task_dir = entry(a, task.id).parent
    task_dir.chmod(mode)
    try:
        _cache(a).keep_only(task.id, [_scope(1)])
    finally:
        task_dir.chmod(0o755)

    assert entry(a, task.id, "job_9").exists()
    warnings = [m for m in capture_logs if str(task_dir) in m]
    assert len(warnings) == 1
    assert fragment in warnings[0]


def _swap_project_level_for_a_link(root: Path, outside: Path) -> Path:
    """Move the project level of *root* aside and put a link to *outside* in its place, as another member could."""
    project = entry(root, 1).parent.parent
    project.rename(project.with_name("moved"))
    project.symlink_to(outside / project.name, target_is_directory=True)
    return project


def _outside_entries(tmp_path: Path) -> tuple[Path, list[Path]]:
    """Build a directory outside every folder that holds entries of task 1 under the project's name."""
    outside = tmp_path / "outside"
    entries = [outside / f"project_{PROJECT_ID}" / "task_1" / name for name in ("job_1.json", "job_9.json")]
    for path in entries:
        _seed(path, b"{}")
    return outside, entries


@_NEEDS_DIR_FD
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("moment", ["listed", "removing"])
def test_invalidate_never_removes_through_a_level_swapped_for_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, strict: bool, moment: str
) -> None:
    (a,) = _roots(tmp_path, "a")
    _seed(entry(a, 1), b"{}")
    outside, outside_entries = _outside_entries(tmp_path)
    cache = _cache(a)
    swapped: list[Path] = []
    real_task_dirs = FolderTaskCache._task_dirs
    real_rmtree = shutil.rmtree

    def swap_once() -> None:
        if not swapped:
            swapped.append(_swap_project_level_for_a_link(a, outside))

    def listed_then_swapped(
        self: FolderTaskCache, root: Path, task_id: int, skipped: list[OSError] | None = None
    ) -> list[Path]:
        found = real_task_dirs(self, root, task_id, skipped)
        swap_once()
        return found

    @functools.wraps(real_rmtree)
    def swapped_then_removed(*args: Any, **kwargs: Any) -> None:
        swap_once()
        real_rmtree(*args, **kwargs)

    with monkeypatch.context() as patch:
        if moment == "listed":
            patch.setattr(FolderTaskCache, "_task_dirs", listed_then_swapped)
        else:
            patch.setattr("cveta2.adapters.s3.folder_task_cache.shutil.rmtree", swapped_then_removed)
        cache.invalidate(1, strict=strict)

    assert swapped == [entry(a, 1).parent.parent]
    assert swapped[0].is_symlink()
    assert [path.read_bytes() for path in outside_entries] == [b"{}", b"{}"]


@_NEEDS_DIR_FD
def test_keep_only_never_unlinks_through_a_level_swapped_for_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (a,) = _roots(tmp_path, "a")
    task = make_task(1)
    _seed(entry(a, task.id), _entry_bytes(task))
    _seed(entry(a, task.id, "job_9"), b"{}")
    outside, outside_entries = _outside_entries(tmp_path)
    cache = _cache(a)
    swapped: list[Path] = []
    real_scandir = os.scandir

    def swapped_then_listed(directory: Any) -> Any:
        # The task directory was reached and is about to be listed: another
        # group member swaps a level above it for a link at this moment.
        if not swapped:
            swapped.append(_swap_project_level_for_a_link(a, outside))
        return real_scandir(directory)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", swapped_then_listed)
        cache.keep_only(task.id, [_scope(1)])

    assert swapped == [entry(a, task.id).parent.parent]
    assert swapped[0].is_symlink()
    assert [path.read_bytes() for path in outside_entries] == [b"{}", b"{}"]
    moved = swapped[0].with_name("moved") / "task_1"
    assert sorted(path.name for path in moved.iterdir()) == ["job_1.json"]


def test_keep_only_and_invalidate_work_without_directory_descriptors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = _roots(tmp_path, "a", "b")
    task = make_task(1)
    for root in (a, b):
        _seed(entry(root, task.id), _entry_bytes(task))
        _seed(entry(root, task.id, "job_9"), b"{}")
        _seed(entry(root, task.id, version=5), b"{}")
    outside = tmp_path / "outside"
    _seed(outside / "task_2" / "job_1.json", b"{}")
    (entry(a, 2).parent.parent / "task_2").symlink_to(outside / "task_2", target_is_directory=True)
    monkeypatch.setattr(os, "supports_dir_fd", set())
    cache = _cache(a, b)

    cache.keep_only(task.id, [_scope(1)])
    for root in (a, b):
        assert sorted(path.name for path in entry(root, task.id).parent.iterdir()) == ["job_1.json"]
    assert cache.get(task, _scope(1)) == _shapes()

    cache.invalidate(task.id)
    cache.invalidate(2, strict=True)
    for root in (a, b):
        assert not entry(root, task.id).parent.exists()
        assert not entry(root, task.id, version=5).parent.exists()
    assert (outside / "task_2" / "job_1.json").exists()
