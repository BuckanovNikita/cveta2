"""Shared cache folders on disk: availability for one run and guarded atomic writes.

A shared cache folder is a directory the team configured, usually a mounted
disk. Nothing here ever creates a folder root: a missing root means the disk
is not mounted, and a directory created in its place would silently collect
files on the local disk. Everything below a root is created group-writable
with the setgid bit and the root's group, so every user of the folder can
write beside the others.
"""

import errno
import os
import stat
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkstemp
from typing import Final, Literal

from loguru import logger

from cveta2.domain.errors import CacheFoldersUnavailableError

FolderState = Literal["ok", "read_only", "missing", "not_a_directory", "unreadable"]

_DIR_MODE: Final = 0o2775
_FILE_MODE: Final = 0o664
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
            + (_STALE_HINT if stale else "")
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

    def record_error(self, root: Path, error: OSError, directory: Path, *, stale: bool = False) -> None:
        """Report a failed read or write below *root*.

        A folder-level error switches the folder off for reads and writes
        and is announced once per folder per run; any other error is
        announced once per directory and the folder stays in use.
        """
        folder_level = is_folder_error(root, error)
        with self._lock:
            if folder_level:
                self._disabled.add(root)
                first = root not in self._disabled_warned
                self._disabled_warned.add(root)
            else:
                first = (root, directory) not in self._path_warned
                self._path_warned.add((root, directory))
            if first and stale:
                self._stale_warned.add(root)
        if not first:
            return
        if folder_level:
            logger.warning(
                f"Общий каталог кэша {root} отключён до конца команды: {type(error).__name__}."
                + (_STALE_HINT if stale else "")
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


def _make_dirs(root: Path, directory: Path, gid: int) -> None:
    if not directory.is_relative_to(root) or ".." in directory.relative_to(root).parts:
        raise ValueError("The directory is not inside the shared cache folder")
    current = root
    for part in directory.relative_to(root).parts:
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
    under *root* (``ValueError``).
    """
    _make_dirs(root, directory, root.stat().st_gid)


def write_file_atomic(root: Path, destination: Path, data: bytes) -> None:
    """Write *data* to *destination* below *root* so that a reader only ever sees a finished file.

    The bytes go to a uniquely named sibling that is renamed into place, so
    two writers of one file leave one complete copy and no leftovers.
    """
    gid = root.stat().st_gid
    _make_dirs(root, destination.parent, gid)
    descriptor, temporary = mkstemp(prefix=f"{destination.name}.tmp", dir=destination.parent)
    tmp_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            if hasattr(os, "fchown"):
                with _quietly(tmp_path):
                    os.fchown(descriptor, -1, gid)
                with _quietly(tmp_path):
                    os.fchmod(descriptor, _FILE_MODE)
        tmp_path.replace(destination)
    finally:
        tmp_path.unlink(missing_ok=True)


def copy_file_atomic(root: Path, source: Path, destination: Path) -> None:
    """Copy the bytes of *source* to *destination* below *root* through ``write_file_atomic``."""
    write_file_atomic(root, destination, source.read_bytes())
