"""Health checks for cveta2 configuration and caches.

Called by ``cveta2 doctor``.  All checks log their results via loguru
and return ``True`` when everything is fine.  With ``--cache`` the
permission check also repairs what the running user owns and names the
users who have to repair the rest themselves.
"""

import errno
import functools
import os
import pwd
import stat
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from loguru import logger
from pydantic import ValidationError

from cveta2.composition.configuration import (
    CacheConfig,
    CvatConfig,
    ImageCacheConfig,
    get_config_path,
    is_cache_disabled,
    resolve_cache_locations,
    warn_ignored_personal_paths,
)
from cveta2.composition.diagnostics import check_aws_credentials, check_clearml_configuration
from cveta2.composition.files import FolderState, default_cache_base, folder_state
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.output import PREVIEW_LIMIT
from cveta2.interfaces.commands.interactive._history import prompt_history_dir

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Iterator

    from cveta2.composition.configuration import CacheLocations

_FOLDER_STATE_RU: Final[dict[FolderState, str]] = {
    "ok": "OK",
    "read_only": "только чтение",
    "missing": "нет каталога",
    "not_a_directory": "это не каталог",
    "unreadable": "нет прав на чтение",
}
# A shared cache folder in one of these states can be read.
_READABLE_STATES: Final[frozenset[FolderState]] = frozenset({"ok", "read_only"})
# Prefix of the label of a shared cache folder among the cache roots.
_FOLDER_LABEL: Final = "cache_folders["


def configure_doctor(parser: "argparse.ArgumentParser") -> None:
    """Declare the ``doctor`` command arguments."""
    parser.add_argument(
        "--cache",
        action="store_true",
        help=(
            "Fix cache permissions: grant the group rw on files and rwx on "
            "directories for every cache path owned by the current user, and "
            "list the users who must run this themselves for the rest."
        ),
    )


def run_doctor(args: "argparse.Namespace | None" = None) -> None:
    """Run all doctor checks and log a final summary."""
    fix_cache = args is not None and args.cache
    try:
        ok = check_config()
    except (Cveta2Error, ValidationError, OSError) as error:
        logger.error(f"doctor: обязательная проверка конфигурации недоступна: {error}")
        ok = False
    logger.info("doctor: AWS — необязательная проверка")
    try:
        if not check_aws_credentials():
            logger.warning("doctor: необязательная проверка AWS не пройдена")
    except (Cveta2Error, OSError) as error:
        logger.warning(f"doctor: необязательная проверка AWS недоступна: {error}")
    logger.info("doctor: ClearML — необязательная проверка")
    try:
        if not check_clearml_configuration():
            logger.warning("doctor: необязательная проверка ClearML не пройдена")
    except (Cveta2Error, OSError) as error:
        logger.warning(f"doctor: необязательная проверка ClearML недоступна: {error}")
    if is_cache_disabled() and not fix_cache:
        logger.info("doctor: проверка кэша отключена (CVETA2_DISABLE_CACHE=true)")
    else:
        try:
            if not check_cache_permissions(fix=fix_cache):
                logger.warning("doctor: необязательная проверка кэша не пройдена")
        except (Cveta2Error, ValidationError, OSError) as error:
            logger.warning(f"doctor: необязательная проверка кэша недоступна: {error}")
    if ok:
        logger.info("doctor: обязательные проверки пройдены")
    else:
        logger.error("doctor: обязательные проверки не пройдены")
        sys.exit(1)


def check_config() -> bool:
    """Validate that the user config is correct.

    Returns ``True`` when everything looks good.
    """
    logger.info("doctor: checking configuration …")

    config_path = get_config_path()

    # --- Config file existence ---
    if not config_path.is_file():
        logger.warning(f"Config file not found: {config_path}. Run 'cveta2 setup' or set env variables.")
    else:
        logger.info(f"Config file: {config_path}")
    cfg = CvatConfig.load(config_path)

    problems: list[str] = []

    if not cfg.host:
        problems.append("'host' is not configured (set CVAT_HOST or cvat.host in config)")

    has_password = bool(cfg.username and cfg.password)
    if not has_password:
        problems.append("No credentials: provide CVAT_USERNAME + CVAT_PASSWORD")

    locations = _cache_locations(config_path)
    if locations is not None and locations.configured:
        # Shared cache folders replace the personal image cache directories.
        if not _any_folder_readable(locations.folders):
            problems.append("ни один общий каталог кэша из cache_folders не доступен для чтения")
        warn_ignored_personal_paths(locations.ignored_personal_paths)
    else:
        _report_image_cache()

    if problems:
        for p in problems:
            logger.error(f"config: {p}")
        return False

    logger.info("Config: OK")
    return True


def _cache_locations(config_path: Path) -> "CacheLocations | None":
    """Resolve the shared cache folders; a failure only warns, the check is optional."""
    try:
        return resolve_cache_locations(config_path)
    except Cveta2Error as error:
        logger.warning(f"doctor: необязательная проверка cache_folders недоступна: {error}")
        return None


def _any_folder_readable(folders: tuple[Path, ...]) -> bool:
    """Log the state of every shared cache folder and tell whether at least one can be read."""
    readable = False
    for root in folders:
        state = folder_state(root)
        if state == "ok":
            logger.info(f"cache_folders: {root} — {_FOLDER_STATE_RU[state]}")
        else:
            logger.warning(f"cache_folders: {root} — {_FOLDER_STATE_RU[state]}")
        readable = readable or state in _READABLE_STATES
    return readable


def _report_image_cache() -> None:
    """Log whether each personal image cache directory exists; a missing one only warns."""
    try:
        ic_cfg = ImageCacheConfig.load()
    except (ValidationError, Cveta2Error, OSError) as error:
        logger.warning(f"doctor: необязательная проверка image_cache недоступна: {error}")
        ic_cfg = ImageCacheConfig()
    if not ic_cfg.projects:
        logger.info("image_cache: no projects configured (optional)")
    else:
        for proj_name, proj_dir in ic_cfg.projects.items():
            if not proj_dir.is_dir():
                logger.warning(f"image_cache.{proj_name}: необязательный каталог отсутствует: {proj_dir}")
            else:
                logger.info(f"image_cache.{proj_name}: {proj_dir} — OK")


def collect_cache_roots(config_path: Path | None = None) -> dict[str, Path]:
    """Return every cache directory tree cveta2 may write, keyed by its label.

    With shared cache folders configured: every folder, labelled
    ``cache_folders[<index in the list>]``, and cveta2's own cache base;
    the personal cache roots are not used then.  Otherwise: the explicit
    ``image_cache`` project dirs, the ``cache`` section's global and
    per-project roots, and cveta2's own cache base (task annotations
    plus unfinished upload manifests).  Config files are not caches and
    are left out: they are per-user by design.

    Roots that do not exist are dropped, and a root nested inside
    another one is dropped too — the outer walk already covers it.
    A shared cache folder is the exception: inside a root that is not
    a folder it is kept, because only its own walk leaves symbolic
    links alone and scans the group; the outer walk skips it.
    """
    locations = resolve_cache_locations(config_path)
    if locations.configured:
        labelled = {f"{_FOLDER_LABEL}{index}]": root for index, root in enumerate(locations.folders)}
    else:
        labelled = _personal_cache_roots(config_path)
    labelled["cache_dir"] = default_cache_base()

    existing = [(label, path.resolve()) for label, path in labelled.items() if path.is_dir()]
    existing.sort(key=lambda item: len(item[1].parts))
    roots: dict[str, Path] = {}
    for label, path in existing:
        shared = label.startswith(_FOLDER_LABEL)
        if any(
            (path == kept or kept in path.parents) and (not shared or kept_label.startswith(_FOLDER_LABEL))
            for kept_label, kept in roots.items()
        ):
            continue
        roots[label] = path
    return roots


def _personal_cache_roots(config_path: Path | None) -> dict[str, Path]:
    """Return the cache roots the personal configuration names, keyed by their label."""
    labelled: dict[str, Path] = {
        f"image_cache.{name}": path for name, path in ImageCacheConfig.load(config_path).projects.items()
    }
    cache_cfg = CacheConfig.load(config_path)
    if cache_cfg.images_root is not None:
        labelled["cache.images_root"] = cache_cfg.images_root
    if cache_cfg.tasks_root is not None:
        labelled["cache.tasks_root"] = cache_cfg.tasks_root
    for name, settings in cache_cfg.projects.items():
        if settings.images_root is not None:
            labelled[f"cache.projects.{name}.images_root"] = settings.images_root
        if settings.tasks_root is not None:
            labelled[f"cache.projects.{name}.tasks_root"] = settings.tasks_root
    return labelled


def check_cache_permissions(*, fix: bool = False) -> bool:
    """Check that cache entries are group-accessible; with *fix*, repair them.

    Files must have group read+write; directories must have group
    read+write+execute so that all users in the same group can use and
    update the cache.  ``chmod`` only works for the owner, so *fix*
    repairs the running user's own entries and the rest are reported
    together with the users who must run the fix themselves.

    A shared cache folder is group-writable, so another member can plant
    a symbolic link in it, also while the walk runs: its walk goes by
    directory descriptors and never enters, examines or changes anything
    through one.  It is also scanned for paths of another group and
    directories without setgid, which are only reported.

    Returns ``True`` when nothing is left broken.
    """
    roots = collect_cache_roots()
    if not roots:
        logger.info("doctor: no cache directories to check permissions for")
        return True

    logger.info(f"doctor: {'fixing' if fix else 'checking'} cache group permissions in {len(roots)} location(s) …")
    unfixed: Counter[str] = Counter()
    # Prompt history is per-user by design; it must not become group-writable.
    excluded = frozenset({prompt_history_dir().resolve()})
    # A folder nested in another root is walked once, under its own label and rules.
    folder_roots = frozenset(root for label, root in roots.items() if label.startswith(_FOLDER_LABEL))

    for label, root in roots.items():
        shared = label.startswith(_FOLDER_LABEL)
        result = _scan_permissions(
            root, fix=fix, excluded=excluded if shared else excluded | folder_roots, skip_symlinks=shared
        )
        foreign, lost = _scan_group(root) if shared else (0, 0)
        if foreign or lost:
            logger.warning(
                f"{label} ({root}): у {foreign} путей группа отличается от группы корня, у {lost} каталогов нет setgid"
            )
        if result.fixed:
            logger.info(f"{label} ({root}): granted group access to {result.fixed} path(s)")
        broken = result.broken
        if broken:
            unfixed.update(owner for _, owner in broken)
            _log_broken_summary(label, root, result.broken_dirs, result.broken_files)
        elif not result.fixed:
            logger.info(f"{label} ({root}): group permissions OK")

    if not unfixed:
        return True
    _log_users_to_notify(unfixed, fix=fix)
    return False


type _BrokenList = list[tuple[Path, str]]


@dataclass
class _ScanResult:
    """Outcome of one walk: what stayed broken and how much was repaired."""

    broken_dirs: "_BrokenList" = field(default_factory=list)
    broken_files: "_BrokenList" = field(default_factory=list)
    fixed: int = 0

    @property
    def broken(self) -> "_BrokenList":
        """Every still-broken entry, directories first."""
        return self.broken_dirs + self.broken_files


def _scan_permissions(
    root_dir: Path, *, fix: bool = False, excluded: "frozenset[Path]" = frozenset(), skip_symlinks: bool = False
) -> "_ScanResult":
    """Walk *root_dir* checking group access, repairing owned paths when *fix*.

    Directories whose resolved path is in *excluded* are skipped with their
    contents.  With *skip_symlinks* (a shared cache folder) a symbolic link
    is never examined, entered or changed: where the platform has directory
    descriptors the walk goes by them, so this also holds for a directory
    that another user swaps for a link while the walk runs.
    """
    result = _ScanResult()
    if skip_symlinks and _walks_by_descriptor():
        _scan_folder(root_dir, result, fix=fix, excluded=excluded)
        return result

    def check(path: Path, *, is_dir: bool) -> bool:
        out = result.broken_dirs if is_dir else result.broken_files
        return _check_one(path, is_dir=is_dir, out=out, fix=fix, skip_symlinks=skip_symlinks)

    def record_unreadable(error: OSError) -> None:
        logger.warning(f"doctor: cannot read {error.filename} ({error}) — directory contents not checked")
        if error.filename is not None:
            check(Path(error.filename), is_dir=True)

    for root, dirs, files in os.walk(root_dir, onerror=record_unreadable):
        root_path = Path(root)
        dirs[:] = [name for name in dirs if (root_path / name).resolve() not in excluded]
        result.fixed += check(root_path, is_dir=True)
        for fname in files:
            result.fixed += check(root_path / fname, is_dir=False)

    return result


def _walks_by_descriptor() -> bool:
    """Tell whether this platform can list, examine and open entries relative to an open directory."""
    return (
        {os.open, os.stat} <= os.supports_dir_fd
        and os.scandir in os.supports_fd
        and os.stat in os.supports_follow_symlinks
        and hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "fchmod")
    )


@dataclass(frozen=True)
class _FolderEntry:
    """One entry below a shared cache folder, as the descriptor of its directory shows it."""

    path: Path
    name: str
    parent: int
    status: os.stat_result


# How many levels below a shared cache folder root are examined.  The layout is a few levels deep;
# the limit keeps a tree that another user nested without end from exhausting descriptors or the stack.
_FOLDER_DEPTH_LIMIT = 64


def _folder_entries(
    directory: int,
    path: Path,
    *,
    excluded: "frozenset[tuple[int, int]]" = frozenset(),
    warn: bool = False,
    depth: int = 0,
) -> "Iterator[_FolderEntry]":
    """Yield everything below the open *directory* of a shared cache folder, a directory before its contents.

    Each entry is examined relative to the descriptor of its directory
    without following a link, and a subdirectory is opened the same way.
    So nothing is reached through a symbolic link, also one that another
    user puts in the place of a directory while the walk runs: a path by
    name would be resolved again at every step.  A link is yielded and
    never entered.  *path* is only what the entries are called in
    messages.  A directory whose device and inode are in *excluded* is
    skipped with its contents.  With *warn* a directory that cannot be
    listed is named in a warning; its own entry has been yielded already.
    A directory more than ``_FOLDER_DEPTH_LIMIT`` levels below the root is
    yielded and not entered, with the same warning.
    The ``parent`` descriptor of an entry is open while the entry is in use.
    """
    try:
        with os.scandir(directory) as listing:
            names = sorted(item.name for item in listing)
    except OSError as error:
        if warn:
            logger.warning(f"doctor: cannot read {path} ({error}) — directory contents not checked")
        return
    for name in names:
        child = path / name
        try:
            status = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except OSError as error:
            logger.debug(f"doctor: cannot stat {child}: {error}")
            continue
        is_dir = stat.S_ISDIR(status.st_mode)
        if is_dir and (status.st_dev, status.st_ino) in excluded:
            continue
        yield _FolderEntry(child, name, directory, status)
        if not is_dir:
            continue
        below = _open_below(directory, name, child, warn=warn, depth=depth)
        if below is None:
            continue
        try:
            yield from _folder_entries(below, child, excluded=excluded, warn=warn, depth=depth + 1)
        finally:
            os.close(below)


def _open_below(directory: int, name: str, child: Path, *, warn: bool, depth: int) -> int | None:
    """Open the subdirectory *name* of the open *directory* without following a link, or tell why not.

    Returns ``None``, after a warning when *warn* is set, for a directory
    at the depth limit and for one that cannot be opened; *child* is what
    the warning calls it.
    """
    if depth >= _FOLDER_DEPTH_LIMIT:
        if warn:
            logger.warning(
                f"doctor: cannot read {child} (deeper than {_FOLDER_DEPTH_LIMIT} levels) "
                "— directory contents not checked"
            )
        return None
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
    except OSError as error:
        if warn:
            logger.warning(f"doctor: cannot read {child} ({error}) — directory contents not checked")
        return None


def _identities(paths: "Iterable[Path]") -> "frozenset[tuple[int, int]]":
    """Return the device and inode of every one of *paths* that exists."""
    found = set()
    for path in paths:
        try:
            status = path.stat()
        except OSError:
            continue
        found.add((status.st_dev, status.st_ino))
    return frozenset(found)


def _scan_folder(root_dir: Path, result: "_ScanResult", *, fix: bool, excluded: "frozenset[Path]") -> None:
    """Check a shared cache folder by directory descriptors; see ``_folder_entries``.

    The root is opened without following a link in its last component:
    the caller passes a resolved path, so a link there was put in place
    after that.  A mode is changed only through a descriptor: of the root
    itself, or one opened beside the directory of the entry that was
    examined.
    """
    try:
        root = os.open(root_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        logger.warning(f"doctor: cannot read {root_dir} ({error}) — directory contents not checked")
        result.fixed += _check_one(root_dir, is_dir=True, out=result.broken_dirs, fix=fix, skip_symlinks=True)
        return
    try:
        result.fixed += _settle(
            root_dir,
            os.fstat(root),
            is_dir=True,
            out=result.broken_dirs,
            fix=fix,
            chmod=functools.partial(os.fchmod, root),
        )
        for entry in _folder_entries(root, root_dir, excluded=_identities(excluded), warn=True):
            if stat.S_ISLNK(entry.status.st_mode):
                continue
            is_dir = stat.S_ISDIR(entry.status.st_mode)
            result.fixed += _settle(
                entry.path,
                entry.status,
                is_dir=is_dir,
                out=result.broken_dirs if is_dir else result.broken_files,
                fix=fix,
                chmod=functools.partial(
                    _chmod_examined, entry.name, examined=entry.status, is_dir=is_dir, dir_fd=entry.parent
                ),
            )
    finally:
        os.close(root)


def _scan_group(root: Path) -> tuple[int, int]:
    """Count the paths below *root* of another group and the directories below it without setgid.

    The group is compared with the root's.  Nothing is changed and no
    symbolic link is followed: where the platform has directory
    descriptors the walk goes by them, like the permission check.
    """
    try:
        if not _walks_by_descriptor():
            return _count_group(root.stat().st_gid, _statuses_by_path(root))
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            entries = _folder_entries(directory, root)
            return _count_group(os.fstat(directory).st_gid, (entry.status for entry in entries))
        finally:
            os.close(directory)
    except OSError:
        return 0, 0


def _statuses_by_path(root: Path) -> "Iterator[os.stat_result]":
    """Yield the status of every path below *root*, read by path without following a link at the path."""
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in (*dirs, *files):
            try:
                yield os.lstat(Path(current) / name)
            except OSError:
                continue


def _count_group(group: int, statuses: "Iterable[os.stat_result]") -> tuple[int, int]:
    """Count the *statuses* of another group than *group* and the directories among them without setgid."""
    foreign = lost = 0
    for status in statuses:
        if status.st_gid != group:
            foreign += 1
        if stat.S_ISDIR(status.st_mode) and not status.st_mode & stat.S_ISGID:
            lost += 1
    return foreign, lost


def _check_one(path: Path, *, is_dir: bool, out: "_BrokenList", fix: bool = False, skip_symlinks: bool = False) -> bool:
    """Grant group access to *path* when asked and allowed; else record it.

    Returns ``True`` when the path was repaired.  A path that already
    has the required bits is neither repaired nor recorded.  With
    *skip_symlinks* a symbolic link is left alone: ``chmod`` follows
    links, so a link planted in a shared cache folder could otherwise
    open a file outside it to the group.  The repair then goes through
    a descriptor of the very file that was examined, so a path replaced
    after the check is not repaired either.
    """
    try:
        st = os.lstat(path) if skip_symlinks else path.stat()
    except OSError as e:
        logger.debug(f"doctor: cannot stat {path}: {e}")
        return False
    if skip_symlinks and stat.S_ISLNK(st.st_mode):
        return False
    chmod = functools.partial(_chmod_examined, path, examined=st, is_dir=is_dir) if skip_symlinks else path.chmod
    return _settle(path, st, is_dir=is_dir, out=out, fix=fix, chmod=chmod)


def _settle(  # noqa: PLR0913 - one examined path and how to repair it
    path: Path, status: os.stat_result, *, is_dir: bool, out: "_BrokenList", fix: bool, chmod: "Callable[[int], None]"
) -> bool:
    """Grant group access to the examined *path* through *chmod* when asked and allowed; else record it.

    Returns ``True`` when the path was repaired.  A path that already
    has the required bits is neither repaired nor recorded.
    """
    need = (stat.S_IRGRP | stat.S_IWGRP | stat.S_IXGRP) if is_dir else (stat.S_IRGRP | stat.S_IWGRP)
    if (status.st_mode & need) == need:
        return False
    if fix and status.st_uid == os.getuid() and _grant_group_access(path, status.st_mode | need, chmod):
        return True
    out.append((path, _owner_name(status.st_uid)))
    return False


def _chmod_examined(
    path: str | Path, mode: int, *, examined: os.stat_result, is_dir: bool, dir_fd: int | None = None
) -> None:
    """Set *mode* on *path* only while it still is the file *examined* describes, never through a link.

    ``chmod`` by path follows a link put in place after the check.  The
    path is opened without following a link in its last component and the
    mode is set on the descriptor.  A link there, or any other file than
    the one examined, raises ``OSError``.  With *dir_fd* the path is a
    name in that open directory, so no level above it is resolved again.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if is_dir:
        flags |= getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(path, flags) if dir_fd is None else os.open(path, flags, dir_fd=dir_fd)
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != (examined.st_dev, examined.st_ino):
            # Replaced after the check: reported like a link in the last component.
            raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), os.fspath(path))
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def _grant_group_access(path: Path, mode: int, chmod: "Callable[[int], None]") -> bool:
    """Add the missing group bits to *path* through *chmod*; report failure instead of raising."""
    try:
        chmod(stat.S_IMODE(mode))
    except OSError as e:
        logger.warning(f"doctor: cannot set permissions on {path}: {e}")
        return False
    logger.debug(f"doctor: set permissions {oct(stat.S_IMODE(mode))} on {path}")
    return True


def _owner_name(uid: int) -> str:
    """Return the login name for *uid*, falling back to the bare number."""
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _log_broken_summary(
    label: str,
    root_dir: Path,
    broken_dirs: "_BrokenList",
    broken_files: "_BrokenList",
) -> None:
    """Log a compact summary of permission problems for one cache root."""
    owner_counts = Counter(owner for _, owner in broken_dirs + broken_files)
    owners_str = ", ".join(f"{owner} ({cnt} items)" for owner, cnt in owner_counts.items())

    logger.warning(
        f"{label} ({root_dir}): "
        f"{len(broken_dirs)} dir(s) and {len(broken_files)} file(s) "
        f"not group-accessible. Owners: {owners_str}"
    )

    examples = (broken_dirs + broken_files)[:PREVIEW_LIMIT]
    for path, owner in examples:
        try:
            # The path may have been replaced since it was examined: its own mode, never a link target's.
            mode_str = stat.filemode(os.lstat(path).st_mode)
        except OSError:
            mode_str = "?" * 10
        logger.warning(f"  {mode_str}  {owner}  {path}")

    remaining = len(broken_dirs) + len(broken_files) - len(examples)
    if remaining > 0:
        logger.warning(f"  … and {remaining} more")


def _log_users_to_notify(unfixed: Counter[str], *, fix: bool) -> None:
    """Name the users who have to run the fix on their own files."""
    me = _owner_name(os.getuid())
    mine = unfixed.pop(me, 0)
    if mine and fix:
        logger.warning(f"{mine} path(s) you own could not be repaired — see the errors above")
    elif mine:
        logger.warning(f"{mine} path(s) you own can be repaired here: run 'cveta2 doctor --cache'")
    if not unfixed:
        return
    owners_str = ", ".join(f"{owner} ({cnt} items)" for owner, cnt in sorted(unfixed.items()))
    logger.warning(f"These users own the remaining paths and must run 'cveta2 doctor --cache' themselves: {owners_str}")
