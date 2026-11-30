"""Tests for the run-scoped shared cache folder set and its guarded writes."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import threading
from pathlib import Path
from typing import Any, Literal

import pytest

from cveta2.adapters.files.cache_folders import (
    SharedCacheFolders,
    check_real_levels,
    folder_state,
    is_folder_error,
    make_dirs_below,
    open_directory_below,
    read_file_below,
    read_file_nofollow,
    write_file_atomic,
)
from cveta2.composition.files import (
    CacheFolderRootError,
    cache_folder_entries,
    check_cache_folder_root,
    create_cache_folder_root,
)
from cveta2.domain.configuration.models import ConfigurationError
from cveta2.domain.errors import CacheFoldersUnavailableError, Cveta2Error

_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
_NEEDS_DIR_FD = pytest.mark.skipif(
    not {os.mkdir, os.open, os.rename, os.unlink} <= os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"),
    reason="needs directory descriptors",
)


@pytest.fixture(params=["descriptors", "paths"])
def walk(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Run a write test on the descriptor walk and again on the path-based fallback."""
    if request.param == "paths":
        monkeypatch.setattr(os, "supports_dir_fd", set())
    return str(request.param)


def _tree(root: Path) -> list[str]:
    """List every entry below *root*; a link is listed, never entered."""
    return sorted(
        (Path(parent) / name).relative_to(root).as_posix()
        for parent, directories, files in os.walk(root)
        for name in (*directories, *files)
    )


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


@pytest.mark.parametrize(
    ("action", "fragment", "other"),
    [
        ("write", "не удалось записать в", "не удалось прочитать"),
        ("read", "не удалось прочитать", "не удалось записать"),
    ],
    ids=["write", "read"],
)
def test_path_level_warning_names_the_failed_action(
    tmp_path: Path, capture_logs: list[str], action: Literal["write", "read"], fragment: str, other: str
) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    directory = root / "images" / "x"
    folders.record_error(root, PermissionError(errno.EACCES, "secret-detail"), directory, action=action)
    folders.record_error(root, PermissionError(errno.EACCES, "secret-detail"), directory, action=action)
    named = [m for m in capture_logs if str(directory) in m]
    assert len(named) == 1
    assert fragment in named[0]
    assert other not in named[0]
    assert "PermissionError" in named[0]
    assert "secret-detail" not in named[0]
    assert folders.writable() == (root,)


def test_path_level_warning_reports_a_write_unless_told_otherwise(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    directory = root / "images" / "x"
    folders.record_error(root, PermissionError(errno.EACCES, "x"), directory)
    # One warning per folder and directory, whichever action failed first.
    folders.record_error(root, PermissionError(errno.EACCES, "x"), directory, action="read")
    named = [m for m in capture_logs if str(directory) in m]
    assert len(named) == 1
    assert "не удалось записать в" in named[0]


def test_folder_level_warning_is_the_same_for_a_failed_read(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, OSError(errno.EIO, "x"), root / "images", action="read")
    assert folders.readable() == ()
    named = [m for m in capture_logs if str(root) in m]
    assert len(named) == 1
    assert "отключён" in named[0]
    assert "не удалось прочитать" not in named[0]


def test_vanished_root_is_a_folder_level_error(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    root.rmdir()
    folders.record_error(root, FileNotFoundError(errno.ENOENT, "x"), root / "images")
    assert folders.readable() == ()


@pytest.mark.usefixtures("walk")
def test_new_directories_keep_setgid_and_root_group(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    root.chmod(0o2775)
    write_file_atomic(root, root / "a" / "b" / "c.json", b"{}")
    for directory in (root / "a", root / "a" / "b"):
        assert directory.stat().st_mode & stat.S_ISGID
        assert stat.S_IMODE(directory.stat().st_mode) == 0o2775
        assert directory.stat().st_gid == root.stat().st_gid
    written = (root / "a" / "b" / "c.json").stat()
    assert stat.S_IMODE(written.st_mode) == 0o664
    assert written.st_gid == root.stat().st_gid


@pytest.mark.usefixtures("walk")
def test_new_directories_get_setgid_below_a_plain_root(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    root.chmod(0o775)
    assert not root.stat().st_mode & stat.S_ISGID
    write_file_atomic(root, root / "a" / "b" / "c.json", b"{}")
    make_dirs_below(root, root / "a" / "d")
    for directory in (root / "a", root / "a" / "b", root / "a" / "d"):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o2775
        assert directory.stat().st_gid == root.stat().st_gid
    assert stat.S_IMODE((root / "a" / "b" / "c.json").stat().st_mode) == 0o664


@pytest.mark.skipif(not hasattr(os, "getgroups"), reason="needs POSIX groups")
@pytest.mark.usefixtures("walk")
def test_new_entries_take_the_group_of_the_root(tmp_path: Path) -> None:
    others = [group for group in os.getgroups() if group != os.getegid()]
    if not others:
        pytest.skip("the user belongs to one group only: every new entry gets it anyway")
    root = tmp_path / "c"
    root.mkdir()
    # No setgid on the root: only cveta2's own group change can carry the team group down.
    root.chmod(0o775)
    os.chown(root, -1, others[0])
    write_file_atomic(root, root / "a" / "b" / "c.json", b"{}")
    make_dirs_below(root, root / "a" / "d")
    for created in (root / "a", root / "a" / "b", root / "a" / "d", root / "a" / "b" / "c.json"):
        assert created.stat().st_gid == others[0]


def test_write_never_creates_a_missing_root(tmp_path: Path) -> None:
    root = tmp_path / "absent"
    with pytest.raises(FileNotFoundError):
        write_file_atomic(root, root / "images" / "x.jpg", b"x")
    assert not root.exists()


@pytest.mark.usefixtures("walk")
def test_write_refuses_a_symlinked_level_below_the_root(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "images").symlink_to(outside, target_is_directory=True)
    with pytest.raises(NotADirectoryError):
        write_file_atomic(root, root / "images" / "x.jpg", b"x")
    assert list(outside.iterdir()) == []
    assert folder_state(root) == "ok"


@pytest.mark.usefixtures("walk")
def test_write_refuses_a_symlinked_destination(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    (root / "images" / "x.jpg").symlink_to(secret)
    with pytest.raises(NotADirectoryError):
        write_file_atomic(root, root / "images" / "x.jpg", b"x")
    assert secret.read_bytes() == b"secret"
    assert (root / "images" / "x.jpg").is_symlink()
    assert _tree(root) == ["images", "images/x.jpg"]


@pytest.mark.usefixtures("walk")
def test_write_through_a_symlinked_root_is_allowed(tmp_path: Path) -> None:
    real = tmp_path / "disk"
    real.mkdir()
    root = tmp_path / "mount"
    root.symlink_to(real, target_is_directory=True)
    write_file_atomic(root, root / "images" / "x.jpg", b"x")
    assert (real / "images" / "x.jpg").read_bytes() == b"x"


@pytest.mark.usefixtures("walk")
@pytest.mark.parametrize("level", ["images", "images/org", "task_annotations/v6"])
def test_write_refuses_a_symlinked_level_at_any_depth(tmp_path: Path, level: str) -> None:
    root = tmp_path / "c"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    # The file a followed link would replace, and beside it the place new levels would land.
    (outside / "x.jpg").write_bytes(b"planted")
    link = root / level
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    before = _tree(root)
    for destination in (link / "x.jpg", link / "deeper" / "y.jpg"):
        with pytest.raises(NotADirectoryError) as caught:
            write_file_atomic(root, destination, b"x")
        assert is_folder_error(root, caught.value) is False
    assert _tree(outside) == ["x.jpg"]
    assert (outside / "x.jpg").read_bytes() == b"planted"
    assert _tree(root) == before


@pytest.mark.usefixtures("walk")
def test_failed_write_leaves_no_temporary_file(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images" / "x.jpg").mkdir(parents=True)
    with pytest.raises(IsADirectoryError):
        write_file_atomic(root, root / "images" / "x.jpg", b"x")
    assert _tree(root) == ["images", "images/x.jpg"]


@_NEEDS_DIR_FD
def test_descriptor_walk_refuses_a_link_the_check_missed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    destination = root / "images" / "x.jpg"
    real_lstat = os.lstat
    swapped: list[Path] = []

    def lstat_then_swap(path: Path) -> os.stat_result:
        # The destination is the last level the check looks at. Once it has
        # been looked at, another group member swaps its directory for a link
        # and wins every later race too: no further look sees the link.
        if swapped:
            return Path(path).stat()
        try:
            return real_lstat(path)
        finally:
            if Path(path) == destination:
                swapped.append(destination)
                (root / "images").rmdir()
                (root / "images").symlink_to(outside, target_is_directory=True)

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", lstat_then_swap)
        with pytest.raises(OSError) as caught:  # noqa: PT011 - the errno is asserted below
            write_file_atomic(root, destination, b"x")
    assert swapped == [destination]
    assert caught.value.errno in {errno.ENOTDIR, errno.ELOOP}
    assert list(outside.iterdir()) == []
    assert _tree(root) == ["images"]
    assert (root / "images").is_symlink()


@_SKIP_ROOT
@pytest.mark.usefixtures("walk")
def test_write_below_a_search_only_level(tmp_path: Path) -> None:
    root = tmp_path / "c"
    level = root / "images"
    level.mkdir(parents=True)
    # Write and search, no read: the level can be passed through but not listed.
    level.chmod(0o300)
    try:
        write_file_atomic(root, level / "org" / "x.jpg", b"x")
    finally:
        level.chmod(0o700)
    assert (level / "org" / "x.jpg").read_bytes() == b"x"
    assert _tree(root) == ["images", "images/org", "images/org/x.jpg"]


@pytest.mark.usefixtures("walk")
def test_write_survives_a_refused_group_or_mode_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "c"
    root.mkdir()

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(errno.EPERM, "refused")

    with monkeypatch.context() as patch:
        for name in ("fchown", "chown", "fchmod"):
            patch.setattr(os, name, refuse)
        write_file_atomic(root, root / "a" / "b" / "c.json", b"{}")
    assert (root / "a" / "b" / "c.json").read_bytes() == b"{}"
    assert _tree(root) == ["a", "a/b", "a/b/c.json"]


@pytest.mark.usefixtures("walk")
def test_make_dirs_below_refuses_a_symlinked_level(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "images").symlink_to(outside, target_is_directory=True)
    with pytest.raises(NotADirectoryError):
        make_dirs_below(root, root / "images" / "org" / "p.1")
    assert list(outside.iterdir()) == []
    assert _tree(root) == ["images"]


def test_check_real_levels_ignores_missing_levels_and_the_root(tmp_path: Path) -> None:
    real = tmp_path / "disk"
    (real / "images" / "org").mkdir(parents=True)
    root = tmp_path / "mount"
    root.symlink_to(real, target_is_directory=True)
    check_real_levels(root, root / "images" / "org" / "x.jpg")
    check_real_levels(root, root / "task_annotations" / "v6" / "project_1" / "1.json")
    for outside in (tmp_path / "other" / "x.jpg", root / ".." / "disk" / "images"):
        with pytest.raises(ValueError, match="shared cache folder"):
            check_real_levels(root, outside)
    (real / "images" / "org" / "link.jpg").symlink_to(real / "images")
    with pytest.raises(NotADirectoryError) as caught:
        check_real_levels(root, root / "images" / "org" / "link.jpg")
    assert caught.value.errno == errno.ENOTDIR


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="needs O_NOFOLLOW")
def test_read_file_nofollow_refuses_a_link(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_bytes(b"target-bytes")
    link = tmp_path / "x.jpg"
    link.symlink_to(target)
    assert read_file_nofollow(target) == b"target-bytes"
    with pytest.raises(OSError) as caught:  # noqa: PT011 - the errno is asserted below
        read_file_nofollow(link)
    assert caught.value.errno == errno.ELOOP


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
def test_read_file_nofollow_refuses_a_fifo(tmp_path: Path) -> None:
    fifo = tmp_path / "x.jpg"
    os.mkfifo(fifo)
    errors: list[OSError] = []

    def read() -> None:
        try:
            read_file_nofollow(fifo)
        except OSError as error:
            errors.append(error)

    # A blocking open of a FIFO waits for a writer that never comes.
    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert [error.errno for error in errors] == [errno.EINVAL]


@pytest.mark.usefixtures("walk")
def test_read_file_below_returns_the_bytes(tmp_path: Path) -> None:
    root = tmp_path / "c"
    path = root / "images" / "org" / "p.1" / "x.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"image-bytes")
    assert read_file_below(root, path) == b"image-bytes"


@pytest.mark.usefixtures("walk")
@pytest.mark.parametrize("level", ["images", "images/org"])
def test_read_file_below_refuses_a_symlinked_level(tmp_path: Path, level: str) -> None:
    root = tmp_path / "c"
    root.mkdir()
    path = root / "images" / "org" / "x.jpg"
    outside = tmp_path / "outside"
    # The file a followed link would hand to the reader.
    planted = outside / path.relative_to(root / level)
    planted.parent.mkdir(parents=True)
    planted.write_bytes(b"outside-bytes")
    link = root / level
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    assert path.read_bytes() == b"outside-bytes"
    with pytest.raises(OSError) as caught:  # noqa: PT011 - the class differs between the two walks
        read_file_below(root, path)
    assert is_folder_error(root, caught.value) is False


@_NEEDS_DIR_FD
def test_read_file_below_refuses_a_symlinked_file(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    (root / "images" / "x.jpg").symlink_to(secret)
    with pytest.raises(OSError) as caught:  # noqa: PT011 - the errno is asserted below
        read_file_below(root, root / "images" / "x.jpg")
    assert caught.value.errno == errno.ELOOP


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
@pytest.mark.usefixtures("walk")
def test_read_file_below_refuses_a_fifo(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    fifo = root / "images" / "x.jpg"
    os.mkfifo(fifo)
    errors: list[OSError] = []

    def read() -> None:
        try:
            read_file_below(root, fifo)
        except OSError as error:
            errors.append(error)

    # A blocking open of a FIFO waits for a writer that never comes.
    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert [error.errno for error in errors] == [errno.EINVAL]


@_NEEDS_DIR_FD
def test_read_file_below_refuses_a_link_the_check_missed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "c"
    path = root / "images" / "org" / "x.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"inside-bytes")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.jpg").write_bytes(b"outside-bytes")
    real_lstat = os.lstat
    swapped: list[Path] = []

    def lstat_then_swap(looked_at: Path) -> os.stat_result:
        # The file is the last level the check looks at. Once it has been
        # looked at, another group member swaps its directory for a link and
        # wins every later race too: no further look sees the link.
        if swapped:
            return Path(looked_at).stat()
        try:
            return real_lstat(looked_at)
        finally:
            if Path(looked_at) == path:
                swapped.append(path)
                path.parent.rename(root / "images" / "moved")
                path.parent.symlink_to(outside, target_is_directory=True)

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", lstat_then_swap)
        check_real_levels(root, path)
        with pytest.raises(OSError) as caught:  # noqa: PT011 - the errno is asserted below
            read_file_below(root, path)
    assert swapped == [path]
    assert caught.value.errno in {errno.ENOTDIR, errno.ELOOP}
    assert path.parent.is_symlink()


@pytest.mark.usefixtures("walk")
def test_read_file_below_through_a_symlinked_root_is_allowed(tmp_path: Path) -> None:
    real = tmp_path / "disk"
    (real / "images").mkdir(parents=True)
    (real / "images" / "x.jpg").write_bytes(b"x")
    root = tmp_path / "mount"
    root.symlink_to(real, target_is_directory=True)
    assert read_file_below(root, root / "images" / "x.jpg") == b"x"


@pytest.mark.usefixtures("walk")
def test_read_file_below_refuses_a_path_outside_the_root(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "x.jpg").write_bytes(b"other-bytes")
    for outside in (
        tmp_path / "other" / "x.jpg",
        root / ".." / "other" / "x.jpg",
        root / "images" / "..",
        root,
    ):
        with pytest.raises(ValueError, match="shared cache folder"):
            read_file_below(root, outside)


@pytest.mark.usefixtures("walk")
def test_read_file_below_reports_a_missing_file(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    absent = tmp_path / "absent"
    for folder, path in (
        (root, root / "images" / "x.jpg"),
        (root, root / "images" / "org" / "x.jpg"),
        (absent, absent / "images" / "x.jpg"),
    ):
        with pytest.raises(FileNotFoundError):
            read_file_below(folder, path)
    assert _tree(root) == ["images"]
    assert not absent.exists()


def _open_descriptors() -> int | None:
    """Count the descriptors this process holds, where the platform can tell."""
    table = Path("/proc/self/fd")
    return len(list(table.iterdir())) if table.is_dir() else None


def test_open_directory_below_lists_a_nested_directory(tmp_path: Path, walk: str) -> None:
    root = tmp_path / "c"
    directory = root / "task_annotations" / "v6"
    (directory / "project_3").mkdir(parents=True)
    (directory / "note.txt").write_bytes(b"x")
    before = _open_descriptors()
    with open_directory_below(root, directory) as descriptor:
        assert (descriptor is None) is (walk == "paths")
        with os.scandir(directory if descriptor is None else descriptor) as listing:
            names = sorted(item.name for item in listing)
    assert names == ["note.txt", "project_3"]
    assert _open_descriptors() == before


@_NEEDS_DIR_FD
def test_open_directory_below_gives_a_descriptor_to_look_and_remove_through(tmp_path: Path) -> None:
    root = tmp_path / "c"
    directory = root / "task_annotations" / "v6"
    (directory / "project_3" / "task_1").mkdir(parents=True)
    (directory / "project_3" / "task_1" / "job_1.json").write_bytes(b"{}")
    (directory / "note.txt").write_bytes(b"x")
    with open_directory_below(root, directory) as descriptor:
        assert descriptor is not None
        assert stat.S_ISDIR(os.stat("project_3", dir_fd=descriptor, follow_symlinks=False).st_mode)
        os.unlink("note.txt", dir_fd=descriptor)
        shutil.rmtree("project_3", dir_fd=descriptor)
    assert _tree(root) == ["task_annotations", "task_annotations/v6"]


def test_open_directory_below_opens_the_root_itself(tmp_path: Path, walk: str) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    with open_directory_below(root, root) as descriptor:
        assert (descriptor is None) is (walk == "paths")
        with os.scandir(root if descriptor is None else descriptor) as listing:
            assert [item.name for item in listing] == ["images"]


@pytest.mark.usefixtures("walk")
@pytest.mark.parametrize("level", ["task_annotations", "task_annotations/v6"])
def test_open_directory_below_refuses_a_symlinked_level(tmp_path: Path, level: str) -> None:
    root = tmp_path / "c"
    root.mkdir()
    directory = root / "task_annotations" / "v6"
    outside = tmp_path / "outside"
    # The directory a followed link would hand to the caller.
    planted = outside / directory.relative_to(root / level) / "project_3"
    planted.mkdir(parents=True)
    link = root / level
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    assert [item.name for item in directory.iterdir()] == ["project_3"]
    before = _open_descriptors()
    with (
        pytest.raises(OSError) as caught,  # noqa: PT011 - the errno is asserted below
        open_directory_below(root, directory),
    ):
        pytest.fail("a linked level was opened")
    assert caught.value.errno in {errno.ENOTDIR, errno.ELOOP}
    assert is_folder_error(root, caught.value) is False
    assert _open_descriptors() == before


def test_open_directory_below_through_a_symlinked_root_is_allowed(tmp_path: Path, walk: str) -> None:
    real = tmp_path / "disk"
    (real / "task_annotations" / "v6").mkdir(parents=True)
    root = tmp_path / "mount"
    root.symlink_to(real, target_is_directory=True)
    directory = root / "task_annotations"
    with open_directory_below(root, directory) as descriptor:
        assert (descriptor is None) is (walk == "paths")
        with os.scandir(directory if descriptor is None else descriptor) as listing:
            assert [item.name for item in listing] == ["v6"]


@_NEEDS_DIR_FD
def test_open_directory_below_reports_a_missing_level(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "task_annotations").mkdir(parents=True)
    absent = tmp_path / "absent"
    before = _open_descriptors()
    for folder, directory in (
        (root, root / "task_annotations" / "v6"),
        (root, root / "task_annotations" / "v6" / "project_3"),
        (absent, absent / "task_annotations"),
        (absent, absent),
    ):
        with pytest.raises(FileNotFoundError), open_directory_below(folder, directory):
            pytest.fail("a missing level was opened")
    assert _tree(root) == ["task_annotations"]
    assert not absent.exists()
    assert _open_descriptors() == before


@_NEEDS_DIR_FD
def test_open_directory_below_refuses_a_file_in_place_of_a_level(tmp_path: Path) -> None:
    root = tmp_path / "c"
    root.mkdir()
    (root / "task_annotations").write_bytes(b"a file where a directory belongs")
    for directory in (root / "task_annotations", root / "task_annotations" / "v6"):
        with pytest.raises(NotADirectoryError), open_directory_below(root, directory):
            pytest.fail("a file was opened as a directory")


@pytest.mark.usefixtures("walk")
def test_open_directory_below_refuses_a_directory_outside_the_root(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    for outside in (tmp_path / "other", root / ".." / "other", root / "images" / ".."):
        with pytest.raises(ValueError, match="shared cache folder"), open_directory_below(root, outside):
            pytest.fail("a directory outside the root was opened")


@_NEEDS_DIR_FD
def test_open_directory_below_closes_its_descriptor_when_the_caller_fails(tmp_path: Path) -> None:
    root = tmp_path / "c"
    (root / "images").mkdir(parents=True)
    held: list[int] = []

    def fail_inside() -> None:
        with open_directory_below(root, root / "images") as descriptor:
            assert descriptor is not None
            held.append(descriptor)
            raise RuntimeError

    with pytest.raises(RuntimeError):
        fail_inside()
    with pytest.raises(OSError) as caught:  # noqa: PT011 - the errno is asserted below
        os.fstat(held[0])
    assert caught.value.errno == errno.EBADF


@_SKIP_ROOT
@_NEEDS_DIR_FD
def test_open_directory_below_passes_a_search_only_level(tmp_path: Path) -> None:
    root = tmp_path / "c"
    directory = root / "task_annotations" / "v6"
    (directory / "project_3").mkdir(parents=True)
    (root / "task_annotations").chmod(0o311)
    try:
        with open_directory_below(root, directory) as descriptor:
            assert descriptor is not None
            with os.scandir(descriptor) as listing:
                assert [item.name for item in listing] == ["project_3"]
        with pytest.raises(PermissionError), open_directory_below(root, root / "task_annotations"):
            pytest.fail("a level that cannot be listed was opened for listing")
    finally:
        (root / "task_annotations").chmod(0o755)


def test_summary_shows_copied_only_when_nonzero() -> None:
    from cveta2.domain.storage import DownloadStats

    assert "скопировано" not in DownloadStats(downloaded=1, cached=2, total=3).summary()
    assert "3 скопировано" in DownloadStats(copied=3, total=3).summary()


def test_store_holders_and_lacking_follow_list_order(tmp_path: Path) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files.cache_folders import FolderImageStore

    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    for root in (a, b, c):
        root.mkdir()
    held = b / "images" / "o" / "p.1" / "x.jpg"
    held.parent.mkdir(parents=True)
    held.write_bytes(b"x")
    store = FolderImageStore(SharedCacheFolders([a, b, c]), PurePosixPath("images/o/p.1"))
    assert store.holders("x.jpg") == (b,)
    assert store.lacking("x.jpg") == (a, c)
    assert store.destination(a, "sub/x.jpg") == a / "images" / "o" / "p.1" / "sub" / "x.jpg"


def test_store_treats_a_symlinked_file_as_neither_held_nor_lacking(tmp_path: Path, capture_logs: list[str]) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files.cache_folders import FolderImageStore

    a, b = tmp_path / "a", tmp_path / "b"
    directory = a / "images" / "o" / "p.1"
    directory.mkdir(parents=True)
    b.mkdir()
    (tmp_path / "secret").write_bytes(b"secret")
    (directory / "x.jpg").symlink_to(tmp_path / "secret")
    folders = SharedCacheFolders([a, b])
    store = FolderImageStore(folders, PurePosixPath("images/o/p.1"))
    assert store.holders("x.jpg") == ()
    assert store.lacking("x.jpg") == (b,)
    assert folders.writable() == (a, b)
    assert len([m for m in capture_logs if str(directory) in m]) == 1


def test_store_reports_a_failed_look_and_a_failed_copy_source_as_reads(tmp_path: Path, capture_logs: list[str]) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files.cache_folders import FolderImageStore

    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    looked = a / "images" / "o" / "p.1"
    looked.mkdir(parents=True)
    b.mkdir()
    c.mkdir()
    (tmp_path / "secret").write_bytes(b"secret")
    (looked / "x.jpg").symlink_to(tmp_path / "secret")
    store = FolderImageStore(SharedCacheFolders([a, b, c]), PurePosixPath("images/o/p.1"))
    assert store.holders("x.jpg") == ()
    # b is named as a holder of a file it does not have: the read of the copy source fails.
    assert store.copy_from("y.jpg", (b,), (c,)) == "unreadable"
    for directory in (looked, b / "images" / "o" / "p.1"):
        named = [m for m in capture_logs if str(directory) in m]
        assert len(named) == 1
        assert "не удалось прочитать" in named[0]
        assert "не удалось записать" not in named[0]


@pytest.mark.usefixtures("walk")
def test_store_treats_a_symlinked_level_as_neither_held_nor_lacking(tmp_path: Path, capture_logs: list[str]) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files.cache_folders import FolderImageStore

    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "o" / "p.1").mkdir(parents=True)
    (elsewhere / "o" / "p.1" / "x.jpg").write_bytes(b"x")
    (a / "images").symlink_to(elsewhere, target_is_directory=True)
    folders = SharedCacheFolders([a, b])
    store = FolderImageStore(folders, PurePosixPath("images/o/p.1"))
    assert store.presence("x.jpg") == ((), (b,))
    assert store.holders("x.jpg") == ()
    assert store.lacking("x.jpg") == (b,)
    assert folders.writable() == (a, b)
    assert len([m for m in capture_logs if str(a) in m]) == 1
    assert len([m for m in capture_logs if str(a / "images" / "o" / "p.1") in m]) == 1


def test_store_copy_reports_held_when_no_target_takes_the_file(tmp_path: Path) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files.cache_folders import FolderImageStore

    a, b = tmp_path / "a", tmp_path / "b"
    held = a / "images" / "o" / "p.1" / "x.jpg"
    held.parent.mkdir(parents=True)
    held.write_bytes(b"x")
    b.mkdir()
    store = FolderImageStore(SharedCacheFolders([a, b]), PurePosixPath("images/o/p.1"))
    assert store.copy_from("x.jpg", (a,), (b,)) == "copied"
    assert (b / "images" / "o" / "p.1" / "x.jpg").read_bytes() == b"x"
    assert store.copy_from("x.jpg", (a,), ()) == "held"
    assert store.copy_from("gone.jpg", (a,), (b,)) == "unreadable"
    assert not (b / "images" / "o" / "p.1" / "gone.jpg").exists()
    assert store.write("y.jpg", b"y", ()) is False
    assert store.write("y.jpg", b"y", (a, b)) is True
    assert (a / "images" / "o" / "p.1" / "y.jpg").read_bytes() == b"y"


@pytest.mark.usefixtures("walk")
def test_store_copy_never_follows_a_level_swapped_for_a_link(tmp_path: Path) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files.cache_folders import FolderImageStore

    a, b = tmp_path / "a", tmp_path / "b"
    held = a / "images" / "o" / "p.1" / "x.jpg"
    held.parent.mkdir(parents=True)
    held.write_bytes(b"real")
    b.mkdir()
    outside = tmp_path / "outside"
    (outside / "p.1").mkdir(parents=True)
    (outside / "p.1" / "x.jpg").write_bytes(b"secret")
    store = FolderImageStore(SharedCacheFolders([a, b]), PurePosixPath("images/o/p.1"))
    holders, lacking = store.presence("x.jpg")
    assert holders == (a,)
    assert lacking == (b,)
    # Another member of the group swaps a level for a link after the presence step.
    (a / "images" / "o").rename(a / "images" / "o.moved")
    (a / "images" / "o").symlink_to(outside, target_is_directory=True)
    assert store.copy_from("x.jpg", holders, lacking) == "unreadable"
    assert not (b / "images" / "o" / "p.1" / "x.jpg").exists()
    assert _tree(b) == []
    assert (outside / "p.1" / "x.jpg").read_bytes() == b"secret"


@pytest.mark.usefixtures("walk")
def test_store_reports_a_link_put_at_the_file_after_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    from pathlib import PurePosixPath

    from cveta2.adapters.files import cache_folders
    from cveta2.adapters.files.cache_folders import FolderImageStore

    a = tmp_path / "a"
    directory = a / "images" / "o" / "p.1"
    directory.mkdir(parents=True)
    (tmp_path / "secret").write_bytes(b"secret")
    original = cache_folders.check_real_levels

    def check_then_link(root: Path, path: Path) -> None:
        original(root, path)
        path.symlink_to(tmp_path / "secret")

    monkeypatch.setattr("cveta2.adapters.files.cache_folders.check_real_levels", check_then_link)
    folders = SharedCacheFolders([a])
    store = FolderImageStore(folders, PurePosixPath("images/o/p.1"))
    assert store.presence("x.jpg") == ((), ())
    assert folders.writable() == (a,)
    assert len([m for m in capture_logs if str(directory) in m]) == 1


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


def test_stale_hint_is_shown_after_a_disabled_folder_came_back_and_failed_again(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, OSError(errno.EIO, "x"), root / "images", action="read")
    assert folders.recheck() == ()
    folders.record_error(root, OSError(errno.EIO, "x"), root / "task_annotations", stale=True)
    folders.record_error(root, OSError(errno.EIO, "x"), root / "task_annotations", stale=True)
    warnings = [m for m in capture_logs if str(root) in m]
    assert len(warnings) == 2
    assert "fetch --force" not in warnings[0]
    assert "fetch --force" in warnings[1]


def test_stale_hint_is_shown_after_a_path_level_warning_without_it(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    directory = root / "task_annotations"
    folders.record_error(root, PermissionError(errno.EACCES, "x"), directory, action="read")
    folders.record_error(root, PermissionError(errno.EACCES, "x"), directory, stale=True, action="read")
    folders.record_error(root, PermissionError(errno.EACCES, "x"), directory, stale=True, action="read")
    warnings = [m for m in capture_logs if str(root) in m]
    assert len(warnings) == 2
    assert "fetch --force" in warnings[1]


def test_path_level_error_after_the_folder_was_disabled_says_nothing_more(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    root = tmp_path / "c"
    root.mkdir()
    folders = SharedCacheFolders([root])
    folders.record_error(root, OSError(errno.EIO, "x"), root / "images")
    folders.record_error(root, PermissionError(errno.EACCES, "x"), root / "images" / "o")
    warnings = [m for m in capture_logs if str(root) in m]
    assert len(warnings) == 1
    assert "отключён" in warnings[0]
    assert not any("используется дальше" in m for m in capture_logs)
    assert folders.readable() == ()


@_SKIP_ROOT
def test_read_only_folder_gets_its_own_stale_hint(tmp_path: Path, capture_logs: list[str]) -> None:
    read_only = tmp_path / "ro"
    read_only.mkdir()
    read_only.chmod(0o555)
    absent = tmp_path / "absent"
    SharedCacheFolders([read_only, absent], stale_hint=True)
    (about_read_only,) = [m for m in capture_logs if str(read_only) in m]
    (about_absent,) = [m for m in capture_logs if str(absent) in m]
    assert "fetch --force" in about_read_only
    assert "fetch --force" in about_absent
    # Nothing "comes back" for a folder that is there: the advice names the write permission.
    assert "вернётся" not in about_read_only
    assert "с правом записи" in about_read_only
    assert "вернётся" in about_absent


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


def test_create_cache_folder_root_creates_last_component_only(tmp_path: Path, capture_info_logs: list[str]) -> None:
    root = tmp_path / "cache"
    create_cache_folder_root(root)
    assert stat.S_IMODE(root.stat().st_mode) == 0o2775
    create_cache_folder_root(root)
    assert len([m for m in capture_info_logs if str(root) in m]) == 1


def test_create_cache_folder_root_refuses_missing_parent(tmp_path: Path) -> None:
    with pytest.raises(CacheFolderRootError) as caught:
        create_cache_folder_root(tmp_path / "absent" / "cache")
    assert isinstance(caught.value, ConfigurationError)
    assert "parent directory does not exist" in str(caught.value)
    assert not (tmp_path / "absent").exists()


def test_create_cache_folder_root_refuses_a_file_in_its_place(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    root.write_bytes(b"x")
    with pytest.raises(CacheFolderRootError) as caught:
        create_cache_folder_root(root)
    assert "is not a directory" in str(caught.value)
    assert root.read_bytes() == b"x"


def test_create_cache_folder_root_accepts_a_symlinked_directory(tmp_path: Path, capture_info_logs: list[str]) -> None:
    (tmp_path / "real").mkdir()
    root = tmp_path / "link"
    root.symlink_to(tmp_path / "real", target_is_directory=True)
    create_cache_folder_root(root)
    assert root.is_symlink()
    assert [m for m in capture_info_logs if str(root) in m] == []


def test_cache_folder_entries_make_paths_absolute_without_resolving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    relative = (tmp_path / "x").relative_to(tmp_path)
    assert cache_folder_entries([relative, tmp_path / "link"]) == [str(tmp_path / "x"), str(tmp_path / "link")]


def test_cache_folder_entries_refuse_nested_and_name_no_value(tmp_path: Path) -> None:
    for paths in ([tmp_path / "c", tmp_path / "c" / "sub"], [tmp_path / "c", tmp_path / "c" / ".." / "c"]):
        with pytest.raises(Cveta2Error) as caught:
            cache_folder_entries(paths)
        assert "--cache-folder" in str(caught.value)
        assert str(tmp_path) not in str(caught.value)


@_SKIP_ROOT
@pytest.mark.parametrize("mode", [0o555, 0o000])
def test_create_cache_folder_root_reports_a_parent_it_cannot_use(tmp_path: Path, mode: int) -> None:
    parent = tmp_path / "disk"
    parent.mkdir()
    parent.chmod(mode)
    try:
        with pytest.raises(CacheFolderRootError) as caught:
            create_cache_folder_root(parent / "cache")
    finally:
        parent.chmod(0o755)
    assert "PermissionError" in str(caught.value)
    assert list(parent.iterdir()) == []


@pytest.mark.parametrize("value", ["", ".", "./", "./.", "/", "//"])
def test_cache_folder_entries_refuse_an_empty_value(value: str) -> None:
    with pytest.raises(Cveta2Error) as caught:
        cache_folder_entries([Path(value)])
    assert "--cache-folder" in str(caught.value)
    assert str(Path.cwd()) not in str(caught.value)


def test_check_cache_folder_root_accepts_without_creating(tmp_path: Path) -> None:
    (tmp_path / "there").mkdir()
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    before = _tree(tmp_path)
    for root in (tmp_path / "there", tmp_path / "link", tmp_path / "new"):
        check_cache_folder_root(root)
    assert _tree(tmp_path) == before


def test_check_cache_folder_root_refuses_what_creation_refuses(tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(b"x")
    before = _tree(tmp_path)
    with pytest.raises(CacheFolderRootError) as missing_parent:
        check_cache_folder_root(tmp_path / "absent" / "cache")
    with pytest.raises(CacheFolderRootError) as not_a_directory:
        check_cache_folder_root(tmp_path / "file")
    assert "parent directory does not exist" in str(missing_parent.value)
    assert "is not a directory" in str(not_a_directory.value)
    assert _tree(tmp_path) == before


@_SKIP_ROOT
def test_check_cache_folder_root_reports_a_parent_it_cannot_search(tmp_path: Path) -> None:
    parent = tmp_path / "disk"
    parent.mkdir()
    parent.chmod(0o000)
    try:
        with pytest.raises(CacheFolderRootError) as caught:
            check_cache_folder_root(parent / "cache")
    finally:
        parent.chmod(0o755)
    assert "PermissionError" in str(caught.value)


def test_create_cache_folder_root_accepts_a_root_another_process_made_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    root = tmp_path / "cache"
    real_mkdir = Path.mkdir
    raced: list[Path] = []

    def racing_mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        real_mkdir(self, *args, **kwargs)
        if self == root and not raced:
            # The other process won: the directory is there, and this call is told so.
            raced.append(self)
            raise FileExistsError(errno.EEXIST, "File exists")

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)

    create_cache_folder_root(root)

    assert raced == [root]
    assert root.is_dir()
    assert [m for m in capture_info_logs if str(root) in m] == []


def test_create_cache_folder_root_refuses_a_file_another_process_made_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "cache"

    def racing_mkdir(self: Path, *_args: Any, **_kwargs: Any) -> None:
        self.write_bytes(b"x")
        raise FileExistsError(errno.EEXIST, "File exists")

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)

    with pytest.raises(CacheFolderRootError) as caught:
        create_cache_folder_root(root)

    assert "is not a directory" in str(caught.value)
    assert root.read_bytes() == b"x"


def test_create_cache_folder_root_warns_when_the_mode_cannot_be_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    root = tmp_path / "cache"

    def refusing_fchmod(descriptor: int, mode: int) -> None:
        del descriptor, mode
        raise PermissionError(errno.EPERM, "Operation not permitted")

    def refusing_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        del self, mode, follow_symlinks
        raise PermissionError(errno.EPERM, "Operation not permitted")

    # The mode is set on a descriptor where the platform has them, by path elsewhere.
    monkeypatch.setattr(os, "fchmod", refusing_fchmod)
    monkeypatch.setattr(Path, "chmod", refusing_chmod)

    create_cache_folder_root(root)

    assert root.is_dir()
    warnings = [m for m in capture_info_logs if "права 2775" in m and str(root) in m]
    assert len(warnings) == 1
    assert "PermissionError" in warnings[0]
    assert len([m for m in capture_info_logs if str(root) in m]) == 2


@_NEEDS_DIR_FD
@pytest.mark.parametrize("victim_is", ["directory", "file"])
def test_create_cache_folder_root_never_sets_the_mode_through_a_root_swapped_for_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], victim_is: str
) -> None:
    parent = tmp_path / "disk"
    parent.mkdir()
    victim = tmp_path / "victim"
    if victim_is == "directory":
        victim.mkdir()
        victim.chmod(0o700)
    else:
        victim.write_bytes(b"key")
        victim.chmod(0o600)
    before = stat.S_IMODE(victim.stat().st_mode)
    root = parent / "cache"
    real_mkdir = Path.mkdir
    swapped: list[Path] = []

    def mkdir_then_swap(self: Path, *args: Any, **kwargs: Any) -> None:
        real_mkdir(self, *args, **kwargs)
        if self == root and not swapped:
            # Another user who can write the parent directory swaps the new root for a link.
            swapped.append(self)
            root.rename(parent / "moved")
            root.symlink_to(victim)

    monkeypatch.setattr(Path, "mkdir", mkdir_then_swap)

    create_cache_folder_root(root)

    assert swapped == [root]
    assert stat.S_IMODE(victim.stat().st_mode) == before
    assert len([m for m in capture_logs if "права 2775" in m and str(root) in m]) == 1
