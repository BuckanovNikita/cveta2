"""Tests for the run-scoped shared cache folder set and its guarded writes."""

from __future__ import annotations

import errno
import os
import stat
import threading
from typing import TYPE_CHECKING

import pytest

from cveta2.adapters.files.cache_folders import (
    SharedCacheFolders,
    copy_file_atomic,
    folder_state,
    is_folder_error,
    make_dirs_below,
    write_file_atomic,
)
from cveta2.domain.errors import CacheFoldersUnavailableError

if TYPE_CHECKING:
    from pathlib import Path

_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")


def test_missing_root_is_unavailable_and_never_created(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "absent"
    folders = SharedCacheFolders([root])
    assert folders.readable() == ()
    assert folders.writable() == ()
    assert not root.exists()
    assert [m for m in capture_logs if str(root) in m and "нет каталога" in m] != []


def test_file_in_place_of_root_is_unavailable(tmp_path: Path) -> None:
    root = tmp_path / "file"
    root.write_bytes(b"x")
    assert folder_state(root) == "not_a_directory"
    assert SharedCacheFolders([root]).readable() == ()


@_SKIP_ROOT
def test_read_only_root_is_readable_not_writable(tmp_path: Path) -> None:
    root = tmp_path / "ro"
    root.mkdir()
    root.chmod(0o555)
    folders = SharedCacheFolders([root])
    assert folders.readable() == (root,)
    assert folders.writable() == ()


def test_one_warning_per_unavailable_folder(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "absent"
    folders = SharedCacheFolders([root])
    for _ in range(10):
        folders.readable()
        folders.writable()
    assert len([m for m in capture_logs if str(root) in m]) == 1


def test_stale_hint_is_part_of_the_one_warning(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "absent"
    SharedCacheFolders([root], stale_hint=True)
    assert [m for m in capture_logs if str(root) in m and "fetch --force" in m] == [
        m for m in capture_logs if str(root) in m
    ]
    assert len(capture_logs) == 1


def test_folder_level_error_disables_once_under_concurrency(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    error = OSError(errno.ENOSPC, "secret-detail")
    threads = [threading.Thread(target=folders.record_error, args=(root, error, root / "images")) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert root not in folders.writable()
    assert root not in folders.readable()
    assert len([m for m in capture_logs if "отключён" in m]) == 1


@_SKIP_ROOT
def test_path_level_error_keeps_folder_enabled(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, PermissionError(errno.EACCES, "secret-detail"), root / "images" / "x")
    folders.record_error(root, PermissionError(errno.EACCES, "secret-detail"), root / "images" / "x")
    assert folders.writable() == (root,)
    assert len([m for m in capture_logs if str(root / "images" / "x") in m]) == 1


def test_vanished_root_is_a_folder_level_error(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    root.rmdir()
    folders.record_error(root, FileNotFoundError(errno.ENOENT, "x"), root / "images")
    assert folders.readable() == ()


def test_new_directories_keep_setgid_and_root_group(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    root.chmod(0o2775)
    write_file_atomic(root, root / "a" / "b" / "c.json", b"{}")
    for directory in (root / "a", root / "a" / "b"):
        assert directory.stat().st_mode & stat.S_ISGID
        assert directory.stat().st_gid == root.stat().st_gid
    written = (root / "a" / "b" / "c.json").stat()
    assert stat.S_IMODE(written.st_mode) == 0o664
    assert written.st_gid == root.stat().st_gid


def test_write_never_creates_a_missing_root(tmp_path: Path) -> None:
    root = tmp_path / "absent"
    with pytest.raises(FileNotFoundError):
        write_file_atomic(root, root / "images" / "x.jpg", b"x")
    assert not root.exists()


def test_concurrent_writes_leave_one_complete_file(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    target = root / "images" / "x.jpg"
    payloads = [b"a" * 2**20, b"b" * 2**20]
    threads = [threading.Thread(target=write_file_atomic, args=(root, target, p)) for p in payloads]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert target.read_bytes() in payloads
    assert sorted(p.name for p in target.parent.iterdir()) == ["x.jpg"]


@pytest.mark.parametrize(("write", "word"), [(False, "can be read"), (True, "can be written")])
def test_require_names_cache_folders_when_none_usable(
    tmp_path: Path,
    write: bool,  # noqa: FBT001 - pytest parameter
    word: str,
) -> None:
    with pytest.raises(CacheFoldersUnavailableError, match="cache_folders") as caught:
        SharedCacheFolders([tmp_path / "absent"]).require(write=write)
    assert word in str(caught.value)


def test_recheck_reenables_a_folder_that_came_back(tmp_path: Path) -> None:
    root = tmp_path / "c"
    folders = SharedCacheFolders([root])
    root.mkdir()
    assert folders.recheck() == ()
    assert folders.writable() == (root,)


def test_disabled_warning_once_per_root_across_rechecks(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, OSError(errno.EIO, "x"), root)
    folders.recheck()
    assert folders.writable() == (root,)
    folders.record_error(root, OSError(errno.EIO, "x"), root)
    assert len([m for m in capture_logs if "отключён" in m]) == 1


def test_recheck_warns_stale_once_per_root(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "absent"
    folders = SharedCacheFolders([root])
    assert folders.recheck() == (root,)
    assert folders.recheck() == (root,)
    assert len([m for m in capture_logs if "fetch --force" in m]) == 1


def test_warnings_name_folder_and_error_class_only(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, OSError(errno.ENOSPC, "secret-detail"), root)
    assert capture_logs
    assert not any("secret-detail" in m for m in capture_logs)
    assert any("OSError" in m for m in capture_logs)


def test_require_passes_while_a_folder_is_usable(tmp_path: Path) -> None:
    folders = SharedCacheFolders([tmp_path, tmp_path / "absent"])
    folders.require(write=False)
    folders.require(write=True)
    assert folders.roots == (tmp_path, tmp_path / "absent")


@_SKIP_ROOT
def test_read_only_root_gets_one_read_only_warning(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "ro"
    root.mkdir()
    root.chmod(0o555)
    folders = SharedCacheFolders([root])
    assert len([m for m in capture_logs if str(root) in m and "только для чтения" in m]) == 1
    assert folders.recheck() == (root,)
    assert len([m for m in capture_logs if str(root) in m and "fetch --force" in m]) == 1


def test_recheck_keeps_a_stale_hint_logged_at_construction(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "absent"
    folders = SharedCacheFolders([root], stale_hint=True)
    assert folders.recheck() == (root,)
    assert len(capture_logs) == 1


def test_stale_folder_error_adds_the_hint_to_the_disabled_warning(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, OSError(errno.EROFS, "x"), root / "task_annotations", stale=True)
    assert len([m for m in capture_logs if "отключён" in m and "fetch --force" in m]) == 1


@pytest.mark.parametrize("code", [errno.EROFS, errno.ENOSPC, errno.EDQUOT, errno.EIO])
def test_folder_level_errno_is_a_folder_error_on_a_healthy_root(tmp_path: Path, code: int) -> None:
    assert is_folder_error(tmp_path, OSError(code, "x")) is True
    assert is_folder_error(tmp_path, OSError(errno.EACCES, "x")) is False


def test_make_dirs_below_refuses_a_directory_outside_the_root(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    for outside in (tmp_path / "other" / "x", root / ".." / "escaped"):
        with pytest.raises(ValueError, match="shared cache folder"):
            make_dirs_below(root, outside)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["c"]


def test_make_dirs_below_leaves_existing_directories_untouched(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "a").mkdir(parents=True)
    (root / "a").chmod(0o700)
    make_dirs_below(root, root / "a" / "b")
    assert stat.S_IMODE((root / "a").stat().st_mode) == 0o700
    assert (root / "a" / "b").is_dir()


def test_copy_file_atomic_writes_the_source_bytes(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    source = tmp_path / "source.jpg"
    source.write_bytes(b"image-bytes")
    copy_file_atomic(root, source, root / "images" / "x.jpg")
    assert (root / "images" / "x.jpg").read_bytes() == b"image-bytes"
    assert sorted(p.name for p in (root / "images").iterdir()) == ["x.jpg"]
