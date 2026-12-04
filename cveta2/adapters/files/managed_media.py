"""Resolve exact image references in declared CVAT project caches."""

from __future__ import annotations

from dataclasses import replace
from functools import cache
from os import R_OK, access
from os.path import normpath
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlsplit

from cveta2.adapters.files.cache_folders import FolderImageStore
from cveta2.adapters.files.image_headers import read_image_header
from cveta2.adapters.files.image_search import cache_project_key, real_file_below
from cveta2.adapters.files.media import inspect_images
from cveta2.adapters.s3.download import look_in_folders
from cveta2.domain.cache_folders import IMAGES_SUBDIR
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.publication import MediaLookup, PublicationMedia
from cveta2.domain.paths import _key_prefix_dir, _local_name_from_key, strip_key_prefix
from cveta2.domain.verification.models import Issue, MediaInspection, ValidationOptions

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from cveta2.application.ports.cache_folders import CacheFolders
    from cveta2.domain.managed.publication import PublicationDraft, PublicationImageCache

type _Reference = tuple[str, str, str]
"""One row's ``image_path``, ``s3_image_path`` and ``image_name``, empty where a cell is not text."""


class _Located(NamedTuple):
    """Where a row's image resolved, if anywhere."""

    path: str
    ambiguous: bool
    unlisted: bool = False  # a project's S3 listing would be needed to settle a candidate key


def _find_cached(roots: Sequence[Path], relative: Path) -> str:
    for root in roots:
        candidate = root / relative
        try:
            if real_file_below(root.parents[2], candidate) and access(candidate, R_OK):
                return str(candidate)
        except (OSError, ValueError):
            continue
    return ""


def _normalized_path(directory: Path, raw: str, name: str) -> Path | None:
    """Return the absolute, normalized ``image_path`` of a row when it names a local file called *name*."""
    if not raw or "://" in raw:
        return None
    try:
        path = Path(normpath((directory / Path(raw).expanduser()).absolute()))
    except (OSError, RuntimeError, ValueError):
        return None
    return path if path.name == name else None


def _local_path(directory: Path, raw: str, name: str, by_root: dict[Path, tuple[Path, ...]]) -> str:
    path = _normalized_path(directory, raw, name)
    if path is None:
        return ""
    for root, copies in by_root.items():
        if path != root and path.is_relative_to(root):
            same_name = tuple(copy for copy in copies if copy.name == root.name)
            renamed = tuple(copy for copy in copies if copy.name != root.name)
            return _find_cached((*same_name, *renamed), path.relative_to(root))
    return ""


def _alternate_key(key: str, relative: str, sync_prefix: str, ignored_prefix: str | None) -> str | None:
    if not ignored_prefix:
        return None
    # A cached name can be the unstripped key or the suffix of a longer key.
    other = relative if relative != key else _key_prefix_dir(ignored_prefix) + relative
    if sync_prefix and not other.startswith(_key_prefix_dir(sync_prefix)):
        return None
    return other if strip_key_prefix(other, ignored_prefix) == relative else None


def _s3_reference(uri: str, name: str) -> tuple[str, str] | None:
    if not uri.startswith("s3://") or not name or any(char in uri for char in "?#"):
        return None
    try:
        parts = urlsplit(uri)
    except ValueError:
        return None
    if (
        not parts.netloc
        or parts.netloc != parts.hostname
        or f"s3://{parts.netloc}{parts.path}" != uri
        or parts.path.rsplit("/", 1)[-1] != name
    ):
        return None
    return parts.netloc, parts.path.removeprefix("/")


def _key_name(bucket: str, key: str, project: PublicationImageCache) -> str:
    """Return the local name a sync of *project* gives the object, or ``""`` when its storage does not take it."""
    storage = project.storage
    if storage is None or storage.bucket != bucket:
        return ""
    if storage.prefix and not key.startswith(_key_prefix_dir(storage.prefix)):
        return ""
    try:
        return _local_name_from_key(key, project.ignored_prefix or storage.prefix, original=key)
    except Cveta2Error:
        return ""


def _cached_s3_key(uri: str, name: str, projects: Sequence[PublicationImageCache]) -> _Located:
    reference = _s3_reference(uri, name)
    if reference is None:
        return _Located("", ambiguous=False)
    bucket, key = reference
    matches: dict[str, str] = {}
    ambiguous = unlisted = False
    for project in projects:
        relative = _key_name(bucket, key, project)
        if not relative or project.storage is None:
            continue
        current = tuple(root for root in project.roots if root.name == project.current_directory_name)
        found = _find_cached(current, Path(relative))
        if not found:
            continue
        if other := _alternate_key(key, relative, project.storage.prefix, project.ignored_prefix):
            listed = project.listed_keys
            if listed is None or (key in listed and other in listed):
                ambiguous = True
                unlisted = unlisted or listed is None
                continue
            if key not in listed:
                continue
        matches.setdefault(project.storage.endpoint_url, found)
    if ambiguous or len(matches) > 1:
        return _Located("", ambiguous=True, unlisted=unlisted)
    return _Located(next(iter(matches.values()), ""), ambiguous=False)


def _cached_roots(draft: PublicationDraft, projects: Sequence[PublicationImageCache]) -> dict[Path, tuple[Path, ...]]:
    by_root = {root: project.roots for project in projects for root in project.roots}
    for root, copies in tuple(by_root.items()):
        folder = root.parents[2]
        try:
            alias = folder.resolve() / root.relative_to(folder)
        except (OSError, RuntimeError):
            continue
        by_root.setdefault(alias, copies)
    by_key = {project.key: project.roots for project in projects}
    for value in draft.definition.images.local_root:
        root = Path(value)
        if root.parent.parent.name == IMAGES_SUBDIR:
            key = cache_project_key(root.parent.name, root.name)
            if key in by_key:
                # A recorded root from another machine can identify a relative path.
                by_root.setdefault(root, by_key[key])
    return by_root


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _references(draft: PublicationDraft) -> tuple[_Reference, ...]:
    """Return every row's reference, in row order."""
    columns = draft.annotations.reindex(columns=["image_path", "s3_image_path", "image_name"])
    return tuple(
        (_text(path), _text(uri), _text(name)) for path, uri, name in columns.itertuples(index=False, name=None)
    )


def _resolver(
    directory: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache]
) -> Callable[[str, str, str], _Located]:
    """Resolve a reference by its exact path first and its S3 key second, once per distinct reference."""
    by_root = _cached_roots(draft, projects)

    @cache
    def resolve(path: str, uri: str, name: str) -> _Located:
        if found := _local_path(directory, path, name, by_root):
            return _Located(found, ambiguous=False)
        return _cached_s3_key(uri, name, projects)

    return resolve


def _project_directories(
    draft: PublicationDraft, project: PublicationImageCache, folders: CacheFolders
) -> tuple[Path, ...]:
    """Return every directory an ``image_path`` of *project* can lie below.

    These are the directories the resolver maps to the project (discovered
    ones, their resolved aliases and the recorded ``images.local_root``
    entries) plus its current-name directory in every readable folder,
    whether it exists yet or not, and that directory's resolved alias.
    """
    directories = list(project.roots)
    if project.current_directory is not None:
        directories.extend(folder.joinpath(*project.current_directory.parts) for folder in folders.readable())
    for directory in tuple(directories):
        folder = directory.parents[2]
        try:
            directories.append(folder.resolve() / directory.relative_to(folder))
        except (OSError, RuntimeError):
            continue
    for value in draft.definition.images.local_root:
        root = Path(value)
        if root.parent.parent.name == IMAGES_SUBDIR and cache_project_key(root.parent.name, root.name) == project.key:
            directories.append(root)
    return tuple(dict.fromkeys(directories))


def _claims(
    directory: Path,
    reference: _Reference,
    projects: Sequence[tuple[PublicationImageCache, tuple[Path, ...]]],
) -> set[tuple[int, str]]:
    """Return the (project position, local name) pairs a sync could create and the resolver would then use.

    A claim by key comes from every syncable project whose storage takes
    the row's S3 key; a claim by path from every syncable project with a
    directory the row's ``image_path`` lies below. A claim never depends on
    whether the file is there or on which project the row resolves through.
    """
    raw, uri, name = reference
    claims: set[tuple[int, str]] = set()
    if (s3_reference := _s3_reference(uri, name)) is not None:
        bucket, key = s3_reference
        for index, (project, _) in enumerate(projects):
            if project.syncable and (local_name := _key_name(bucket, key, project)):
                claims.add((index, local_name))
    if (path := _normalized_path(directory, raw, name)) is not None:
        for index, (project, owned) in enumerate(projects):
            if not project.syncable:
                continue
            claims.update(
                (index, path.relative_to(root).as_posix())
                for root in owned
                if path != root and path.is_relative_to(root)
            )
    return claims


def look_for_publication_media(
    directory: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache], folders: CacheFolders
) -> MediaLookup:
    """Look for every image of the draft where a sync of a declared project would put it.

    *projects* carry the directories discovered in the readable folders.
    Every claimed file is looked at once in every readable folder of its
    project's current-name directory, without copying, downloading or
    following a link below a folder root. An image counts as lacking when a
    writable folder has nothing at the place of one of its claimed files,
    and as needing the listing when its S3 key can only be told apart from
    a second candidate key by a project's listing.
    """
    owned = [(project, _project_directories(draft, project, folders)) for project in projects]
    resolve = _resolver(directory, draft, projects)
    claimed: dict[_Reference, set[tuple[int, str]]] = {}
    needs_listing = 0
    for reference in dict.fromkeys(_references(draft)):
        if claims := _claims(directory, reference, owned):
            claimed[reference] = claims
        if resolve(*reference).unlisted:
            needs_listing += 1
    missing: set[tuple[int, str]] = set()
    unavailable = [0] * len(projects)
    for index, project in enumerate(projects):
        if project.current_directory is None:
            continue
        names = sorted({local_name for claims in claimed.values() for at, local_name in claims if at == index})
        if not names:
            continue
        looks = look_in_folders(FolderImageStore(folders, project.current_directory), names)
        missing.update((index, name) for name, look in zip(names, looks, strict=True) if look == "lacking")
        unavailable[index] = looks.count("unavailable")
    lacking = sum(1 for claims in claimed.values() if claims & missing)
    return MediaLookup(
        images=len(claimed), lacking=lacking, needs_listing=needs_listing, unavailable=tuple(unavailable)
    )


def inspect_publication_media(
    directory: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache]
) -> PublicationMedia:
    """Check local headers after resolving exact paths and keys, including cache copies."""
    resolve = _resolver(directory, draft, projects)
    working = draft.annotations.copy()
    resolved = tuple(resolve(*reference) for reference in _references(draft))
    paths = tuple(located.path for located in resolved)
    working["image_path"] = list(paths)
    local = inspect_images(
        working, profile="clearml-yolo", options=ValidationOptions(check_images=True), read_image=read_image_header
    )
    facts = []
    for fact in local.rows:
        located = resolved[fact.row_position]
        if located.path:
            facts.append(fact)
            continue
        issue = Issue(
            code="media_ambiguous" if located.ambiguous else "media_unreadable",
            message=(
                "The S3 image key cannot be uniquely matched to a CVAT project cache file."
                if located.ambiguous
                else "No exact image path or S3 key resolves to a file in a declared CVAT project cache."
            ),
            row_position=fact.row_position,
            columns=("image_path", "s3_image_path"),
        )
        facts.append(replace(fact, issues=(issue,)))
    return PublicationMedia(MediaInspection(tuple(facts)), paths, tuple(project.roots for project in projects))
