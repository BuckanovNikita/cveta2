"""Shared cache folders on disk: availability for one run and guarded atomic writes.

A shared cache folder is a directory the team configured, usually a mounted
disk. Nothing here ever creates a missing folder root: it is reported as
unavailable. A root that exists is written as it is, also when it is the
empty mount point of a disk that is not mounted. Everything below a root is
created group-writable with the setgid bit and the root's group, so every
user of the folder can write beside the others.

Because the folder is group-writable, another member can plant a symlink in
it. A link strictly below a root that is there when a write starts is
refused, never followed (``check_real_levels``). Where the platform has
directory descriptors, the writes and ``read_file_below`` walk the levels by
descriptor, so a level swapped for a link while they run is refused too.
``check_real_levels`` followed by ``read_file_nofollow`` refuses a link that
is there when each of them runs, but does not close the window between the
two calls. The root itself may be a link (a symlinked mount path).
"""

import errno
import os
import secrets
import stat
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path, PurePosixPath
from tempfile import mkstemp
from typing import Final, Literal

from loguru import logger

from cveta2.application.ports.cache_folders import CacheFolders
from cveta2.domain.cache_folders import validate_cache_folders
from cveta2.domain.configuration.models import ConfigurationError
from cveta2.domain.errors import CacheFoldersUnavailableError, Cveta2Error

FolderState = Literal["ok", "read_only", "missing", "not_a_directory", "unreadable"]

_DIR_MODE: Final = 0o2775
_FILE_MODE: Final = 0o664
_READ_CHUNK: Final = 1 << 20
# How a file is opened for reading by path: never through a link at the file, never waiting for a FIFO.
_NOFOLLOW_READ: Final[int] = (
    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
)
# How a level that is already there is opened: to pass through it, which needs no read permission.
_SEARCH_ONLY: Final[int] = getattr(os, "O_PATH", os.O_RDONLY)
# Errors that say the folder as a whole cannot take writes, whatever the path was.
_FOLDER_ERRNOS: Final = frozenset({errno.EROFS, errno.ENOSPC, errno.EDQUOT, errno.EIO})
_UNAVAILABLE_STATES: Final[frozenset[FolderState]] = frozenset({"missing", "not_a_directory", "unreadable"})
_STATE_REASONS: Final[dict[FolderState, str]] = {
    "missing": "нет каталога",
    "not_a_directory": "это не каталог",
    "unreadable": "нет прав на чтение",
}
_STALE_HINT = (
    " В нём могут остаться неактуальные записи кэша аннотаций изменяемых задач; "
    "когда каталог вернётся, выполните cveta2 fetch --force."
)
# A read-only folder did not go away, and this user's own run cannot rewrite its entries.
_STALE_HINT_READ_ONLY = (
    " В нём могут остаться неактуальные записи кэша аннотаций изменяемых задач; "
    "когда в него снова можно будет писать, выполните cveta2 fetch --force "
    "(это может сделать участник с правом записи)."
)


def folder_state(root: Path) -> FolderState:
    """Classify a folder root as it is right now, without creating anything."""
    try:
        mode = root.stat().st_mode
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"
    if not stat.S_ISDIR(mode):
        return "not_a_directory"
    if not os.access(root, os.R_OK | os.X_OK):
        return "unreadable"
    if not os.access(root, os.W_OK | os.X_OK):
        return "read_only"
    return "ok"


def is_folder_error(root: Path, error: OSError) -> bool:
    """Tell whether *error* concerns the whole folder rather than one path inside it."""
    return error.errno in _FOLDER_ERRNOS or folder_state(root) in _UNAVAILABLE_STATES


def _warn_state(root: Path, state: FolderState, *, stale: bool) -> None:
    """Log the one warning of a folder that cannot be fully used."""
    if state == "ok":
        return
    if state == "read_only":
        logger.warning(
            f"Общий каталог кэша {root} доступен только для чтения — новые файлы в него не записываются."
            + (_STALE_HINT_READ_ONLY if stale else "")
        )
        return
    reason = _STATE_REASONS[state]
    logger.warning(
        f"Общий каталог кэша {root} недоступен ({reason}) — до конца команды он не используется."
        + (_STALE_HINT if stale else "")
    )


class SharedCacheFolders:
    """The configured shared cache folders of one command (``CacheFolders``).

    Each root is checked once at construction and again only by ``recheck``,
    so a command does not stat a dead mount for every file. One lock guards
    all state: transfers report errors from several threads.
    """

    def __init__(self, roots: Sequence[Path], *, stale_hint: bool = False) -> None:
        """Check every root once and warn once about each one that cannot be fully used."""
        self._roots = tuple(roots)
        self._lock = threading.Lock()
        self._states: dict[Path, FolderState] = {root: folder_state(root) for root in self._roots}
        self._disabled: set[Path] = set()
        self._disabled_warned: set[Path] = set()
        self._path_warned: set[tuple[Path, Path]] = set()
        self._stale_warned: set[Path] = set()
        for root, state in self._states.items():
            _warn_state(root, state, stale=stale_hint)
            if stale_hint and state != "ok":
                self._stale_warned.add(root)

    @property
    def roots(self) -> tuple[Path, ...]:
        """Return every configured folder in list order, spelled as configured."""
        return self._roots

    def readable(self) -> tuple[Path, ...]:
        """Return the enabled folders that can be read, in list order."""
        with self._lock:
            return tuple(
                root for root in self._roots if root not in self._disabled and self._states[root] in {"ok", "read_only"}
            )

    def writable(self) -> tuple[Path, ...]:
        """Return the enabled folders that can be written, in list order."""
        with self._lock:
            return tuple(root for root in self._roots if root not in self._disabled and self._states[root] == "ok")

    def require(self, *, write: bool) -> None:
        """Raise ``CacheFoldersUnavailableError`` when no folder can be read (or written)."""
        if write:
            if not self.writable():
                raise CacheFoldersUnavailableError(
                    "No shared cache folder in cache_folders can be written; "
                    "check permissions and free space: cveta2 doctor"
                )
        elif not self.readable():
            raise CacheFoldersUnavailableError(
                "No shared cache folder in cache_folders can be read; check that the disks are mounted: cveta2 doctor"
            )

    def record_error(
        self,
        root: Path,
        error: OSError,
        directory: Path,
        *,
        stale: bool = False,
        action: Literal["write", "read"] = "write",
    ) -> None:
        """Report a failed read or write below *root*.

        A folder-level error switches the folder off for reads and writes
        and is announced once per folder per run; any other error is
        announced once per directory and the folder stays in use. An error
        of one path in a folder that is already switched off says nothing
        new: the folder is not "still in use". *action* says whether a
        write or a read (a look counts as a read) failed: it only words the
        warning of one directory, and a directory is announced once
        whichever of the two failed there first.

        With *stale* the warning carries the stale-entries hint. A folder
        that was announced without the hint (an earlier error that changed
        no task) is announced once more, so the hint is never lost.
        """
        folder_level = is_folder_error(root, error)
        with self._lock:
            hint_due = stale and root not in self._stale_warned
            # Switched off by this error or by an earlier one: nothing below it is used any more.
            off = folder_level or root in self._disabled
            if off:
                self._disabled.add(root)
                first = root not in self._disabled_warned or hint_due
                self._disabled_warned.add(root)
            else:
                first = (root, directory) not in self._path_warned or hint_due
                self._path_warned.add((root, directory))
            if first and stale:
                self._stale_warned.add(root)
        if not first:
            return
        if off:
            logger.warning(
                f"Общий каталог кэша {root} отключён до конца команды: {type(error).__name__}."
                + (_STALE_HINT if stale else "")
            )
        elif action == "read":
            logger.warning(
                f"Общий каталог кэша {root}: не удалось прочитать {directory} ({type(error).__name__}); "
                "каталог используется дальше." + (_STALE_HINT if stale else "")
            )
        else:
            logger.warning(
                f"Общий каталог кэша {root}: не удалось записать в {directory} ({type(error).__name__}); "
                "каталог используется дальше." + (_STALE_HINT if stale else "")
            )

    def recheck(self) -> tuple[Path, ...]:
        """Read every root's state again and return the roots that are still not writable.

        A folder switched off earlier is used again once its root is fine.
        Each returned root gets the stale-entries warning unless this run
        already logged that hint for it.
        """
        states = {root: folder_state(root) for root in self._roots}
        with self._lock:
            self._states = states
            self._disabled -= {root for root, state in states.items() if state == "ok"}
            blocked = tuple(root for root in self._roots if states[root] != "ok")
            unwarned = [root for root in blocked if root not in self._stale_warned]
            self._stale_warned.update(unwarned)
        for root in unwarned:
            _warn_state(root, states[root], stale=True)
        return blocked


@contextmanager
def _quietly(path: Path) -> Iterator[None]:
    """Let one group or mode change of a new entry fail without failing the write."""
    try:
        yield
    except OSError as error:
        logger.debug(f"Не удалось выставить группу или права на {path}: {type(error).__name__}")


def _parts_below(root: Path, path: Path) -> tuple[str, ...]:
    """Return the components of *path* below *root*; *path* must lie lexically under *root*."""
    if not path.is_relative_to(root) or ".." in path.relative_to(root).parts:
        raise ValueError("The directory is not inside the shared cache folder")
    return path.relative_to(root).parts


def check_real_levels(root: Path, path: Path) -> None:
    """Refuse *path* when a level strictly below *root*, *path* included, is a symlink.

    Each existing level is looked at with ``os.lstat``; a symlink raises
    ``NotADirectoryError``, an error of that one path and not of the folder.
    The walk ends at the first level that does not exist. *root* itself is
    never looked at, so a symlinked root stays legal. *path* must lie
    lexically under *root* (``ValueError``).
    """
    current = root
    for part in _parts_below(root, path):
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            return
        if stat.S_ISLNK(mode):
            raise NotADirectoryError(errno.ENOTDIR, "symlink inside a shared cache folder")


def _walks_by_descriptor() -> bool:
    """Tell whether this platform can create, open and rename relative to an open directory."""
    return (
        {os.mkdir, os.open, os.rename, os.unlink} <= os.supports_dir_fd
        and hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "fchown")
    )


def _make_level(name: str, parent: int) -> bool:
    """Create the directory *name* in the open directory *parent*; tell whether this call created it."""
    try:
        os.mkdir(name, dir_fd=parent)
    except FileExistsError:
        return False
    return True


def _open_levels(root: Path, parts: Sequence[str], *, create: bool, listable: bool = False) -> tuple[int, int]:
    """Open the directory *parts* below *root* and return its descriptor and the root's group.

    Each level is opened relative to its parent's descriptor without
    following a link, so a level that another user swaps for a symlink at
    any moment fails here instead of leading the caller out of the folder.
    With *create* a missing level is created first; without it a missing
    level raises ``FileNotFoundError``. The root is opened by path: it may
    be a symlink, and it is never created. The caller closes the descriptor.

    A level that was already there is opened for search only, so it needs
    no read permission. A level this call created is opened for reading:
    its group and mode are set through the descriptor, which a search-only
    descriptor does not allow. With *listable* the last level is opened for
    reading too, so the caller can list it.
    """
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        gid = os.fstat(descriptor).st_gid
        current = root
        for index, part in enumerate(parts, start=1):
            current = current / part
            created = create and _make_level(part, descriptor)
            access = os.O_RDONLY if created or (listable and index == len(parts)) else _SEARCH_ONLY
            parent = descriptor
            descriptor = os.open(part, access | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            if created:
                # The group first: chmod drops the setgid bit for a group the user is not in.
                with _quietly(current):
                    os.fchown(descriptor, -1, gid)
                with _quietly(current):
                    os.fchmod(descriptor, _DIR_MODE)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor, gid


def _make_dirs(root: Path, directory: Path, gid: int) -> None:
    current = root
    for part in _parts_below(root, directory):
        current = current / part
        try:
            # One level at a time and never the root: a missing root must stay missing.
            current.mkdir()
        except FileExistsError:
            continue
        # The group first: chmod drops the setgid bit for a group the user is not in.
        if hasattr(os, "chown"):
            with _quietly(current):
                os.chown(current, -1, gid)
        with _quietly(current):
            current.chmod(_DIR_MODE)


def make_dirs_below(root: Path, directory: Path) -> None:
    """Create the missing levels of *directory* strictly below *root*.

    The root itself is never created: a missing root raises
    ``FileNotFoundError``. New levels get ``0o2775`` and the root's group;
    existing ones are left as they are. *directory* must lie lexically
    under *root* (``ValueError``), and no level below the root may be a
    symlink (``check_real_levels``).
    """
    check_real_levels(root, directory)
    if _walks_by_descriptor():
        descriptor, _ = _open_levels(root, _parts_below(root, directory), create=True)
        os.close(descriptor)
    else:
        _make_dirs(root, directory, root.stat().st_gid)


def _fill_temporary(descriptor: int, data: bytes, gid: int, temporary: Path) -> None:
    """Write *data* to the open temporary file, give it the root's group and the shared mode, close it."""
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
        if hasattr(os, "fchown"):
            with _quietly(temporary):
                os.fchown(descriptor, -1, gid)
            with _quietly(temporary):
                os.fchmod(descriptor, _FILE_MODE)


def _write_by_descriptor(root: Path, destination: Path, data: bytes) -> None:
    directory, gid = _open_levels(root, _parts_below(root, destination.parent), create=True)
    try:
        name = f"{destination.name}.tmp{secrets.token_hex(4)}"
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        renamed = False
        try:
            _fill_temporary(descriptor, data, gid, destination.with_name(name))
            # A rename never follows a link at the destination: one planted after the check is replaced.
            os.replace(name, destination.name, src_dir_fd=directory, dst_dir_fd=directory)
            renamed = True
        finally:
            if not renamed:
                with suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=directory)
    finally:
        os.close(directory)


def _write_by_path(root: Path, destination: Path, data: bytes) -> None:
    gid = root.stat().st_gid
    _make_dirs(root, destination.parent, gid)
    check_real_levels(root, destination)
    descriptor, temporary = mkstemp(prefix=f"{destination.name}.tmp", dir=destination.parent)
    tmp_path = Path(temporary)
    try:
        _fill_temporary(descriptor, data, gid, tmp_path)
        tmp_path.replace(destination)
    finally:
        tmp_path.unlink(missing_ok=True)


def write_file_atomic(root: Path, destination: Path, data: bytes) -> None:
    """Write *data* to *destination* below *root* so that a reader only ever sees a finished file.

    The bytes go to a uniquely named sibling that is renamed into place, so
    two writers of one file leave one complete copy and no leftovers. A
    symlink below the root that is there when the write starts is refused: a
    linked level or a linked *destination* fails (``check_real_levels``).
    Where the platform allows it, the levels, the sibling and the rename are
    reached through directory descriptors, so a level swapped for a link
    after that check fails too. A link planted at *destination* after the
    check is replaced by the rename, never followed.
    """
    check_real_levels(root, destination)
    if _walks_by_descriptor():
        _write_by_descriptor(root, destination, data)
    else:
        _write_by_path(root, destination, data)


CopyOutcome = Literal["copied", "held", "unreadable"]


class FolderImageStore:
    """One directory of images kept the same in every shared cache folder.

    *relative_dir* is the directory below each folder root, for instance a
    project's ``images/<organization>/<project>.<ID>``. Paths are joined
    lexically and never resolved, so a link planted in a folder is seen as a
    link: a root with a link at a level of the path or at the file itself
    neither holds the file nor lacks it, which keeps the link from being
    copied from, written through or replaced. Where the platform has
    directory descriptors, the look at a file and the read of a holder walk
    the levels by descriptor, so a level swapped for a link while they run
    is refused too. No folder root is created.
    """

    def __init__(self, folders: CacheFolders, relative_dir: PurePosixPath) -> None:
        """Keep the folder set of the run and the directory below each root."""
        self._folders = folders
        self._relative_dir = relative_dir

    @property
    def folders(self) -> CacheFolders:
        """Return the run-scoped folder set the store reads and writes."""
        return self._folders

    def destination(self, root: Path, local_name: str) -> Path:
        """Return where *local_name* lives below *root*; a lexical join, nothing is resolved."""
        return root.joinpath(*self._relative_dir.parts, *PurePosixPath(local_name).parts)

    @staticmethod
    def _mode_below(root: Path, destination: Path) -> int:
        """Return the file mode of *destination* below *root*, never reached through a link.

        A link that is there when the look starts is refused
        (``check_real_levels``). Where the platform allows it, the levels
        are then opened one by one by descriptor and the file is looked at
        relative to the last one, so a level swapped for a link after that
        check is refused instead of showing a file outside the folder. A
        link found at the file itself raises ``NotADirectoryError`` like a
        linked level; a missing level or file raises ``FileNotFoundError``.
        """
        check_real_levels(root, destination)
        if _walks_by_descriptor() and os.stat in os.supports_dir_fd and os.stat in os.supports_follow_symlinks:
            directory, _ = _open_levels(root, _parts_below(root, destination.parent), create=False)
            try:
                mode = os.stat(destination.name, dir_fd=directory, follow_symlinks=False).st_mode
            finally:
                os.close(directory)
        else:
            mode = os.lstat(destination).st_mode
        if stat.S_ISLNK(mode):
            # A link put at the file after the check: reported like one the check found.
            raise NotADirectoryError(errno.ENOTDIR, "symlink inside a shared cache folder")
        return mode

    def _entry(self, root: Path, local_name: str) -> Literal["file", "absent", "other"]:
        """Look at the destination below *root* without following a link.

        A linked level, a link at the file and any other failed look are
        reported once per directory and leave the root out for this file.
        """
        destination = self.destination(root, local_name)
        try:
            mode = self._mode_below(root, destination)
        except FileNotFoundError:
            return "absent"
        except OSError as error:
            self._folders.record_error(root, error, destination.parent, action="read")
            return "other"
        return "file" if stat.S_ISREG(mode) else "other"

    def presence(self, local_name: str) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
        """Return ``holders`` and ``lacking`` of *local_name* from one look at every folder."""
        writable = set(self._folders.writable())
        readable = self._folders.readable()
        entries = {root: self._entry(root, local_name) for root in readable}
        return (
            tuple(root for root in readable if entries[root] == "file"),
            tuple(root for root in readable if root in writable and entries[root] == "absent"),
        )

    def holders(self, local_name: str) -> tuple[Path, ...]:
        """Return the readable folders that hold *local_name* as a regular file, in list order."""
        return tuple(root for root in self._folders.readable() if self._entry(root, local_name) == "file")

    def lacking(self, local_name: str) -> tuple[Path, ...]:
        """Return the writable folders with nothing at the place of *local_name*, in list order."""
        return tuple(root for root in self._folders.writable() if self._entry(root, local_name) == "absent")

    def can_read(self, local_name: str, holders: Sequence[Path]) -> bool:
        """Tell whether this user can open *local_name* in one of *holders*.

        A copy another member saved without read permission for the group
        is there but useless to this user: it never becomes an
        ``image_path``. The file is opened as a copy between folders opens
        it, never through a link below the holder, and closed at once; a
        holder that cannot be opened is reported as a failed read.
        """
        for holder in holders:
            source = self.destination(holder, local_name)
            try:
                descriptor = _open_file_below(holder, source)
                try:
                    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                        raise OSError(errno.EINVAL, "not a regular file in a shared cache folder")
                finally:
                    os.close(descriptor)
            except OSError as error:
                self._folders.record_error(holder, error, source.parent, action="read")
                continue
            return True
        return False

    def copy_from(self, local_name: str, holders: Sequence[Path], targets: Sequence[Path]) -> CopyOutcome:
        """Copy *local_name* from the first holder that can be read into every target.

        The file is read once. ``copied`` means at least one target took it,
        ``held`` that it was read but no target took it, ``unreadable`` that
        no holder could be read. Each failure is reported for its own folder.
        The read never follows a link below the holder
        (``read_file_below``): a level swapped for a link since the presence
        step makes that holder unreadable instead of handing over a file
        from outside the folder.
        """
        for holder in holders:
            source = self.destination(holder, local_name)
            try:
                data = read_file_below(holder, source)
            except OSError as error:
                self._folders.record_error(holder, error, source.parent, action="read")
                continue
            return "copied" if self.write(local_name, data, targets) else "held"
        return "unreadable"

    def write(self, local_name: str, data: bytes, targets: Sequence[Path]) -> bool:
        """Write *data* as *local_name* into every target; true when at least one took it."""
        written = False
        for target in targets:
            destination = self.destination(target, local_name)
            try:
                write_file_atomic(target, destination, data)
            except OSError as error:
                self._folders.record_error(target, error, destination.parent)
            else:
                written = True
        return written


def _read_regular(descriptor: int) -> bytes:
    """Return every byte of the open regular file *descriptor* and close it.

    Anything that is not a regular file raises ``OSError`` (``EINVAL``)
    without being read.
    """
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "not a regular file in a shared cache folder")
        chunks: list[bytes] = []
        while chunk := os.read(descriptor, _READ_CHUNK):
            chunks.append(chunk)
    finally:
        os.close(descriptor)
    return b"".join(chunks)


def read_file_nofollow(path: Path) -> bytes:
    """Return the bytes of the regular file *path* without following a link in its last component.

    A symlink raises ``OSError`` (``ELOOP``); anything else that is not a
    regular file raises ``OSError`` (``EINVAL``) without being read, so a
    planted FIFO cannot hang the caller. Links in the levels above the file
    are the caller's to rule out (``check_real_levels``).
    """
    return _read_regular(os.open(path, _NOFOLLOW_READ))


def read_file_below(root: Path, path: Path) -> bytes:
    """Read a whole regular file below *root* without following a symlink at any level below the root.

    Where the platform has directory descriptors, the levels and the file
    are opened one by one relative to the level above, so a level or a file
    that another user swaps for a link at any moment raises ``OSError``
    (``ENOTDIR`` or ``ELOOP``) instead of handing over a file outside the
    folder. Elsewhere a link that is there when the read starts is refused
    (``check_real_levels``, ``read_file_nofollow``). Anything that is not a
    regular file raises ``OSError`` (``EINVAL``); a missing level or file
    raises ``FileNotFoundError``. The root itself may be a symlink. *path*
    must lie lexically under *root* (``ValueError``).
    """
    return _read_regular(_open_file_below(root, path))


def _open_file_below(root: Path, path: Path) -> int:
    """Open *path* below *root* for reading as ``read_file_below`` reaches it; the caller closes the descriptor."""
    # The name is checked too: ".." as the last component would open the level above.
    _parts_below(root, path)
    levels = _parts_below(root, path.parent)
    if not _walks_by_descriptor():
        check_real_levels(root, path)
        return os.open(path, _NOFOLLOW_READ)
    directory, _ = _open_levels(root, levels, create=False)
    try:
        return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)


@contextmanager
def open_directory_below(root: Path, directory: Path) -> Iterator[int | None]:
    """Yield a descriptor of the existing *directory* below *root*, opened without following a symlink below the root.

    Where the platform has directory descriptors, the levels are opened one
    by one relative to the level above, so a level that another user swaps
    for a link at any moment raises ``OSError`` (``ENOTDIR`` or ``ELOOP``)
    instead of handing over a directory outside the folder. The descriptor
    is open for reading: list it with ``os.scandir`` and look at, unlink or
    remove its entries with ``dir_fd``. It is closed on exit. A missing
    level raises ``FileNotFoundError``; the levels above *directory* need
    no read permission.

    Elsewhere a link that is there now is refused (``check_real_levels``)
    and ``None`` is yielded: the caller works by path, and a missing level
    is the caller's to meet. The root itself may be a symlink. *directory*
    must lie lexically under *root* (``ValueError``).
    """
    levels = _parts_below(root, directory)
    if not _walks_by_descriptor():
        check_real_levels(root, directory)
        yield None
        return
    descriptor, _ = _open_levels(root, levels, create=False, listable=True)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


class CacheFolderRootError(ConfigurationError):
    """The root of a shared cache folder cannot be created by ``setup``."""


def cache_folder_entries(paths: Sequence[Path]) -> list[str]:
    """Return *paths* as the ``cache_folders`` entries ``setup`` stores.

    Each path is made absolute from the home and the current directory.
    Symlinks are not resolved, so a folder keeps the spelling the team
    configured, and a trailing slash is dropped. An invalid list raises
    ``Cveta2Error`` that names the flag and no value.
    """
    try:
        if any(not path.parts for path in paths):
            # An empty value or "." would silently become the current directory.
            raise ValueError("empty cache folder")  # noqa: TRY301 - reported as the one list error below
        return validate_cache_folders([str(path.expanduser().absolute()) for path in paths])
    except (ValueError, RuntimeError):
        # RuntimeError: a "~user" whose home directory is unknown.
        raise Cveta2Error(
            "Invalid --cache-folder list: folders must be absolute paths without '~', '.' or '..' components, "
            "distinct, and not inside one another"
        ) from None


def check_cache_folder_root(root: Path) -> None:
    """Refuse a shared cache folder root that ``setup`` could not use or create; write nothing.

    An existing directory, or a symlink to one, passes; so does a missing
    root whose parent directory exists. ``setup`` runs this for every folder
    before its first write, so a refusal leaves no file and no earlier root
    behind. A parent that exists but cannot be written is found only by the
    creation itself.
    """
    try:
        if root.is_dir():
            return
        if root.exists() or root.is_symlink():
            raise CacheFolderRootError(f"Shared cache folder {root} exists and is not a directory")
        if not root.parent.is_dir():
            raise CacheFolderRootError(f"Cannot create shared cache folder {root}: its parent directory does not exist")
    except OSError as error:
        # A parent that cannot be searched: the checks fail like the creation itself would.
        raise CacheFolderRootError(f"Cannot create shared cache folder {root}: {type(error).__name__}") from error


def create_cache_folder_root(root: Path) -> None:
    """Create the root of a shared cache folder that ``setup`` was asked to configure.

    This is the one place that creates a root, and only its last component:
    a missing parent usually means the disk is not mounted. An existing
    directory, or a symlink to one, is accepted as it is, also when another
    process creates it first. A new root gets ``0o2775`` so every user of the
    folder can write beside the others; a mode that cannot be set is reported
    with a warning and the root is kept. Where the platform has directory
    descriptors the mode is set on a descriptor opened without following a
    link, so a root swapped for a link right after its creation is reported
    the same way and what the link names keeps its mode.
    """
    check_cache_folder_root(root)
    try:
        if root.is_dir():
            return
        try:
            root.mkdir()
        except FileExistsError:
            # Another process made the entry after the check.
            if root.is_dir():
                return
            raise CacheFolderRootError(f"Shared cache folder {root} exists and is not a directory") from None
    except OSError as error:
        raise CacheFolderRootError(f"Cannot create shared cache folder {root}: {type(error).__name__}") from error
    try:
        if _walks_by_descriptor() and hasattr(os, "fchmod"):
            # By descriptor and never through a link: a user who can write the parent directory
            # could swap the new root for a link to another directory before the mode is set.
            descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchmod(descriptor, _DIR_MODE)
            finally:
                os.close(descriptor)
        else:
            root.chmod(_DIR_MODE)
    except OSError as error:
        logger.warning(f"Не удалось выставить права 2775 на общий каталог кэша {root}: {type(error).__name__}")
    logger.info(f"Создан общий каталог кэша {root}")
