"""Tests for the annotation cache kept in every shared cache folder."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from cveta2.adapters.files.cache_folders import SharedCacheFolders
from cveta2.adapters.s3.folder_task_cache import FolderTaskCache
from cveta2.adapters.s3.task_cache import S3CacheBackend
from cveta2.application.ports.cache import TaskMeta
from cveta2.application.ports.dtos import RawDataMeta, RawFrame
from cveta2.domain.cache import CACHE_SCHEMA_VERSION
from tests.fixtures.fake_s3 import FakeS3Client
from tests.helpers import make_task, output_tree
from tests.test_task_cache import _entry_bytes, _job, _scope, _shapes

if TYPE_CHECKING:
    from pathlib import Path

    from cveta2.domain.models import TaskInfo

PROJECT_ID = 3

_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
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
    _seed(entry(a, task.id), _entry_bytes(task, shapes=_shapes(1)))
    entry(a, task.id).chmod(0o000)
    _seed(entry(b, task.id), _entry_bytes(task, shapes=_shapes(2)))
    cache = _cache(a, b)

    assert cache.get(task, _scope(1)) == _shapes(2)
    warnings = [m for m in capture_logs if str(a) in m]
    assert len(warnings) == 1
    assert "PermissionError" in warnings[0]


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
