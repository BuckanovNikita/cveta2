"""Local image lookup, preserving search order and duplicate selection."""

import errno
import os
import stat
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

from loguru import logger

from cveta2.adapters.files.cache_folders import check_real_levels
from cveta2.domain.output import preview_names
from cveta2.domain.paths import pick_latest_duplicate


def _escapes_search_dir(name: str) -> bool:
    """Whether *name* is absolute or climbs out through a ``..`` component."""
    path = PurePosixPath(name)
    return path.is_absolute() or ".." in path.parts


def _inside(path: Path, excluded: Path | None) -> bool:
    """Whether the real location of *path* lies under *excluded*."""
    return excluded is not None and path.resolve().is_relative_to(excluded)


def _build_basename_index(search_dir: Path, excluded: Path | None = None) -> dict[str, list[Path]]:
    """Walk *search_dir* recursively, mapping basename → sorted file paths.

    Directories whose real location lies under *excluded* are not entered.
    """
    index: dict[str, list[Path]] = {}
    for root, dirs, files in os.walk(search_dir):
        root_path = Path(root)
        dirs[:] = [name for name in dirs if not _inside(root_path / name, excluded)]
        for file_name in files:
            candidate = root_path / file_name
            if not _inside(candidate, excluded):
                index.setdefault(file_name, []).append(candidate)
    for paths in index.values():
        paths.sort()
    return index


def folder_location(path: Path, folder_roots: Sequence[Path]) -> tuple[Path, Path] | None:
    """Return the shared cache folder root that *path* lies under and *path* in checkable form, or ``None``.

    *path* is first made absolute and its ``.`` and ``..`` components are
    collapsed lexically; no link is followed for that. A root is matched as
    configured and with its own symlinks resolved, so a path that names a
    folder by its real location is recognized too. The root comes back in
    the spelling the path uses. The returned path has no ``..`` component,
    so it can be walked level by level from the root.
    """
    # ``Path.resolve`` would follow links; only the spelling is normalized here.
    absolute = Path(os.path.normpath(path.absolute()))
    for root in folder_roots:
        if absolute.is_relative_to(root):
            return root, absolute
    for root in folder_roots:
        resolved = Path(os.path.realpath(root))
        if absolute.is_relative_to(resolved):
            return resolved, absolute
    return None


def _real_entry_below(root: Path, path: Path, kind: int) -> bool:
    """Whether *path* is an entry of file type *kind* reached from *root* through no symlink below the root.

    A missing entry, a symlink at any level below *root* (*path* included), a
    ``..`` component and an entry of another type all give ``False``. *root*
    itself is never looked at, so a symlinked root stays legal. A level that
    cannot be looked at raises its ``OSError``.
    """
    try:
        check_real_levels(root, path)
        return stat.S_IFMT(os.lstat(path).st_mode) == kind
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return False


def real_file_below(root: Path, path: Path) -> bool:
    """Whether *path* is a regular file below *root* that no symlink below the root leads to."""
    return _real_entry_below(root, path, stat.S_IFREG)


def real_directory_below(root: Path, path: Path) -> bool:
    """Whether *path* is a directory below *root* that no symlink below the root leads to."""
    return _real_entry_below(root, path, stat.S_IFDIR)


def _build_real_basename_index(search_dir: Path, excluded: Path | None) -> dict[str, list[Path]]:
    """Map basename → sorted regular files below *search_dir*, never entering or listing a symlink.

    Directories whose real location lies under *excluded* are not entered. A
    directory that cannot be listed raises its ``OSError``, which names it;
    one that is missing or was removed during the walk is skipped.
    """
    index: dict[str, list[Path]] = {}
    pending = [search_dir]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                listed = list(entries)
        except FileNotFoundError:
            continue
        for entry in listed:
            path = Path(entry.path)
            if entry.is_dir(follow_symlinks=False):
                if not _inside(path, excluded):
                    pending.append(path)
            elif entry.is_file(follow_symlinks=False) and not _inside(path, excluded):
                index.setdefault(entry.name, []).append(path)
    for paths in index.values():
        paths.sort()
    return index


def _match_recursive(
    search_dir: Path,
    name: str,
    index: dict[str, list[Path]],
) -> Path | None:
    """Match *name* by basename in the recursive *index* of *search_dir*.

    When the same basename exists at several paths the lexicographic max
    wins (mirrors the "latest month folder" convention of
    :func:`build_server_file_mapping`).
    """
    candidates = index.get(PurePosixPath(name).name)
    if not candidates:
        return None
    return pick_latest_duplicate(str(search_dir), name, candidates)


def _search_one_dir(
    search_dir: Path,
    remaining: set[str],
    found: dict[str, Path],
    excluded: Path | None,
) -> None:
    """Move names found in *search_dir* from *remaining* into *found*.

    A direct path join comes first, then a recursive basename search.
    """
    for name in list(remaining):
        candidate = search_dir / name
        if candidate.is_file() and not _inside(candidate, excluded):
            found[name] = candidate
            remaining.discard(name)
    if not remaining:
        return
    index = _build_basename_index(search_dir, excluded)
    for name in list(remaining):
        match = _match_recursive(search_dir, name, index)
        if match is not None:
            found[name] = match
            remaining.discard(name)


def _search_folder_dir(
    folder_root: Path, directory: Path, names: Sequence[str], excluded: Path | None
) -> dict[str, Path]:
    """Locate *names* in *directory*, which lies in the shared cache folder *folder_root*.

    The two passes are those of :func:`_search_one_dir`, but nothing is
    reached through a symlink below *folder_root*: a linked level above or
    inside *directory* is not entered and a linked file is not a file. When
    *directory* or a directory below it cannot be read, that directory is
    reported in one warning and *directory* locates nothing: whatever was
    located before the fault is dropped with it.
    """
    located: dict[str, Path] = {}
    try:
        check_real_levels(folder_root, directory)
        for name in names:
            candidate = directory / name
            if real_file_below(directory, candidate) and not _inside(candidate, excluded):
                located[name] = candidate
    except OSError as error:
        _warn_unreadable(directory, error)
        return {}
    remaining = set(names) - located.keys()
    if not remaining:
        return located
    try:
        index = _build_real_basename_index(directory, excluded)
    except OSError as error:
        # A listing error names the directory that could not be listed.
        _warn_unreadable(Path(error.filename) if error.filename else directory, error)
        return {}
    for name in remaining:
        match = _match_recursive(directory, name, index)
        if match is not None:
            located[name] = match
    return located


def resolve_images(
    image_names: Iterable[str],
    search_dirs: list[Path],
    *,
    exclude: Path | None = None,
    folder_roots: Sequence[Path] = (),
) -> tuple[dict[str, Path], list[str]]:
    """Find image files on disk by searching *search_dirs* in order.

    Each directory is probed in two passes: a direct path join (supports
    names containing subpaths), then a recursive basename search over the
    whole tree.  Earlier search directories always win over later ones.
    Absolute names and names with a ``..`` component are never looked up:
    they are warned about and reported as missing.  Files located under
    *exclude* (an export's own output directory) are never returned.

    *folder_roots* are the configured shared cache folders. A search
    directory that lies under one of them is searched by the folder rules:
    no symlink below the folder root is followed, and a directory that cannot
    be read is reported in a warning and skipped. Such a directory is searched
    as an absolute path without ``..`` components (see
    :func:`folder_location`), and so are the paths found in it. Every other
    search directory follows links and raises the ``OSError`` it meets.

    Returns
    -------
    found : dict[str, Path]
        Mapping ``image_name -> local_path`` for images that were found.
    missing : list[str]
        Image names that could not be located in any search directory.

    """
    found: dict[str, Path] = {}
    remaining = set(image_names)
    unsafe = sorted(name for name in remaining if _escapes_search_dir(name))
    if unsafe:
        logger.warning(f"Пропущены имена изображений вне директории поиска ({len(unsafe)}): {preview_names(unsafe)}")
    remaining.difference_update(unsafe)
    excluded = exclude.resolve() if exclude is not None else None

    for search_dir in search_dirs:
        if not remaining:
            break
        location = folder_location(search_dir, folder_roots)
        if location is None and not search_dir.is_dir():
            logger.debug(f"Директория поиска не существует: {search_dir}")
            continue
        if _inside(search_dir, excluded):
            logger.warning(f"Директория поиска внутри выходной директории пропущена: {search_dir}")
            continue
        if location is None:
            _search_one_dir(search_dir, remaining, found, excluded)
            continue
        folder_root, directory = location
        located = _search_folder_dir(folder_root, directory, sorted(remaining), excluded)
        found.update(located)
        remaining.difference_update(located)

    missing = sorted(remaining | set(unsafe))
    return found, missing


def _warn_unreadable(directory: Path, error: OSError) -> None:
    """Report a directory inside a shared cache folder that this user cannot read."""
    logger.warning(
        f"Каталог {directory} общего каталога кэша не читается ({type(error).__name__}) — изображения в нём не ищутся."
    )


def _warn_unreadable_once(directory: Path, error: OSError, warned: set[Path] | None) -> None:
    """Report *directory* unless *warned* already holds it; without a set, report every time."""
    if warned is not None:
        if directory in warned:
            return
        warned.add(directory)
    _warn_unreadable(directory, error)


def _is_link(path: Path) -> bool:
    """Whether *path* itself is a symlink; a path that cannot be looked at is not one."""
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except OSError:
        return False


def _link_error() -> OSError:
    """Return the error of a level that is a symlink, as the folder writers raise it."""
    return NotADirectoryError(errno.ENOTDIR, "symlink inside a shared cache folder")


def searchable_cache_dir(directory: Path) -> bool:
    """Whether this user can list and enter *directory* of a shared cache folder; a closed one is reported.

    A directory that is not there counts as searchable: a lookup in it finds nothing.
    """
    if os.access(directory, os.R_OK | os.X_OK) or not os.path.lexists(directory):
        return True
    _warn_unreadable(directory, PermissionError(errno.EACCES, os.strerror(errno.EACCES)))
    return False


def _subdirectories(directory: Path, warned: set[Path] | None = None) -> list[Path]:
    """List the directories directly inside *directory* in name order; a missing one has none.

    A symlink is never listed, whatever it points at: it is reported in a
    warning, as a directory that cannot be read is. With *warned*, a
    directory it already holds is not reported again.
    """
    found: list[Path] = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink():
                    _warn_unreadable_once(Path(entry.path), _link_error(), warned)
                elif entry.is_dir(follow_symlinks=False):
                    found.append(Path(entry.path))
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as error:
        _warn_unreadable_once(directory, error, warned)
        return []
    return sorted(found)


def cache_project_key(organization: str, project: str) -> str:
    """Return what identifies the CVAT project of the directory ``<organization>/<project>``.

    A project directory is named ``<name>.<ID>``, and a rename in CVAT leaves
    the old directory beside the new one. Directories of one organization
    that end in the same ``.<ID>`` are therefore one project. A directory
    without such a suffix is a project of its own; the dot kept in an ID key
    stops it from matching a directory that is named with the bare number.
    """
    _name, dot, suffix = project.rpartition(".")
    if dot and suffix.isascii() and suffix.isdigit():
        return f"{organization}/.{suffix}"
    return f"{organization}/{project}"


def cache_project_dirs(images_root: Path, *, warned: set[Path] | None = None) -> list[tuple[str, Path]]:
    """List the project directories of one ``images/`` root of a shared cache folder, in name order.

    A project directory lies two levels below the root; each is returned
    with the key of its project, which the directories a rename left behind
    share. A missing root has none; a directory that cannot be listed is
    reported in a warning and has none. A symlink is never taken for a
    directory, at the root (the ``images/`` level of its folder), the
    organization or the project level: it is reported in a warning.
    A caller that discovers the same roots more than once passes one
    *warned* set to every call, so each directory is reported once.
    """
    if _is_link(images_root):
        _warn_unreadable_once(images_root, _link_error(), warned)
        return []
    return [
        (cache_project_key(organization.name, project.name), project)
        for organization in _subdirectories(images_root, warned)
        for project in _subdirectories(organization, warned)
    ]


def resolve_images_in_cache_folders(
    image_names: Iterable[str],
    images_roots: Sequence[Path],
    *,
    exclude: Path | None = None,
) -> tuple[dict[str, Path], list[str], int]:
    """Find each image in exactly one project of the shared cache folders.

    *images_roots* are the ``images/`` subtrees of the folders, in list
    order; the parent of each is its folder root. A name is looked up in
    every project directory as :func:`resolve_images` looks it up in a search
    directory of a shared cache folder: no symlink below the folder root is
    followed, at a directory level or at the file. Directories of
    one project (the same directory in several folders, or the directories a
    rename left behind) are one project: the first directory that holds the
    file wins, in folder order and then in name order. A name found in more
    than one project is not picked by name order: it is reported missing and
    counted as ambiguous. Absolute names and names with a ``..`` component
    are reported missing. A project directory that cannot be read, or that
    holds a directory that cannot be read, is reported in a warning and
    skipped.

    Returns
    -------
    found : dict[str, Path]
        Mapping ``image_name -> local_path`` for images found in one project.
    missing : list[str]
        Every other image name, sorted.
    ambiguous : int
        How many of the missing names were found in more than one project.

    """
    names = set(image_names)
    safe = {name for name in names if not _escapes_search_dir(name)}
    excluded = exclude.resolve() if exclude is not None else None
    # Each name maps to the projects that hold it; a name held by two projects is settled as ambiguous.
    projects_by_name: dict[str, dict[str, Path]] = {name: {} for name in safe}
    for images_root in images_roots:
        for project, directory in cache_project_dirs(images_root):
            remaining = {
                name for name, holders in projects_by_name.items() if len(holders) <= 1 and project not in holders
            }
            located = _search_folder_dir(images_root.parent, directory, sorted(remaining), excluded)
            for name, path in located.items():
                projects_by_name[name][project] = path
    found = {name: next(iter(holders.values())) for name, holders in projects_by_name.items() if len(holders) == 1}
    ambiguous = sum(len(holders) > 1 for holders in projects_by_name.values())
    return found, sorted(names - found.keys()), ambiguous
