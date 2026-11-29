"""Local image lookup, preserving search order and duplicate selection."""

import os
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

from loguru import logger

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


def resolve_images(
    image_names: Iterable[str],
    search_dirs: list[Path],
    *,
    exclude: Path | None = None,
) -> tuple[dict[str, Path], list[str]]:
    """Find image files on disk by searching *search_dirs* in order.

    Each directory is probed in two passes: a direct path join (supports
    names containing subpaths), then a recursive basename search over the
    whole tree.  Earlier search directories always win over later ones.
    Absolute names and names with a ``..`` component are never looked up:
    they are warned about and reported as missing.  Files located under
    *exclude* (an export's own output directory) are never returned.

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
        if not search_dir.is_dir():
            logger.debug(f"Директория поиска не существует: {search_dir}")
            continue
        if _inside(search_dir, excluded):
            logger.warning(f"Директория поиска внутри выходной директории пропущена: {search_dir}")
            continue
        _search_one_dir(search_dir, remaining, found, excluded)

    missing = sorted(remaining | set(unsafe))
    return found, missing


def _warn_unreadable(directory: Path, error: OSError) -> None:
    """Report a directory inside a shared cache folder that this user cannot read."""
    logger.warning(
        f"Каталог {directory} общего каталога кэша не читается ({type(error).__name__}) — изображения в нём не ищутся."
    )


def _subdirectories(directory: Path) -> list[Path]:
    """List the directories directly inside *directory* in name order; a missing one has none."""
    try:
        with os.scandir(directory) as entries:
            return sorted(Path(entry.path) for entry in entries if entry.is_dir())
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as error:
        _warn_unreadable(directory, error)
        return []


def _project_key(organization: str, project: str) -> str:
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


def cache_project_dirs(images_root: Path) -> list[tuple[str, Path]]:
    """List the project directories of one ``images/`` root of a shared cache folder, in name order.

    A project directory lies two levels below the root; each is returned
    with the key of its project, which the directories a rename left behind
    share. A missing root has none; a directory that cannot be listed is
    reported in a warning and has none.
    """
    return [
        (_project_key(organization.name, project.name), project)
        for organization in _subdirectories(images_root)
        for project in _subdirectories(organization)
    ]


def resolve_images_in_cache_folders(
    image_names: Iterable[str],
    images_roots: Sequence[Path],
    *,
    exclude: Path | None = None,
) -> tuple[dict[str, Path], list[str], int]:
    """Find each image in exactly one project of the shared cache folders.

    *images_roots* are the ``images/`` subtrees of the folders, in list
    order. A name is looked up in every project directory as
    :func:`resolve_images` looks it up in a search directory. Directories of
    one project (the same directory in several folders, or the directories a
    rename left behind) are one project: the first directory that holds the
    file wins, in folder order and then in name order. A name found in more
    than one project is not picked by name order: it is reported missing and
    counted as ambiguous. Absolute names and names with a ``..`` component
    are reported missing. A project directory that cannot be read is reported
    in a warning and skipped.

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
            located: dict[str, Path] = {}
            try:
                _search_one_dir(directory, remaining, located, excluded)
            except OSError as error:
                # Whatever was located before the fault is dropped with the directory.
                _warn_unreadable(directory, error)
                continue
            for name, path in located.items():
                projects_by_name[name][project] = path
    found = {name: next(iter(holders.values())) for name, holders in projects_by_name.items() if len(holders) == 1}
    ambiguous = sum(len(holders) > 1 for holders in projects_by_name.values())
    return found, sorted(names - found.keys()), ambiguous
