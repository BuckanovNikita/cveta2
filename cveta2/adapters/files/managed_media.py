"""Resolve exact image references in declared CVAT project caches."""

from __future__ import annotations

from dataclasses import replace
from functools import cache
from os import R_OK, access
from os.path import normpath
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cveta2.adapters.files.image_headers import read_image_header
from cveta2.adapters.files.image_search import cache_project_key, real_file_below
from cveta2.adapters.files.media import inspect_images
from cveta2.domain.cache_folders import IMAGES_SUBDIR
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.publication import PublicationMedia
from cveta2.domain.paths import _key_prefix_dir, _local_name_from_key, strip_key_prefix
from cveta2.domain.verification.models import Issue, MediaInspection, ValidationOptions

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cveta2.domain.managed.publication import PublicationDraft, PublicationImageCache


def _find_cached(roots: Sequence[Path], relative: Path) -> str:
    for root in roots:
        candidate = root / relative
        try:
            if real_file_below(root.parents[2], candidate) and access(candidate, R_OK):
                return str(candidate)
        except (OSError, ValueError):
            continue
    return ""


def _local_path(directory: Path, raw: str, name: str, by_root: dict[Path, tuple[Path, ...]]) -> str:
    if not raw or "://" in raw:
        return ""
    try:
        path = Path(normpath((directory / Path(raw).expanduser()).absolute()))
    except (OSError, RuntimeError, ValueError):
        return ""
    if path.name != name:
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


def _cached_s3_key(uri: str, name: str, projects: Sequence[PublicationImageCache]) -> tuple[str, bool]:
    reference = _s3_reference(uri, name)
    if reference is None:
        return "", False
    bucket, key = reference
    matches: dict[str, str] = {}
    ambiguous = False
    for project in projects:
        storage = project.storage
        if storage is None or storage.bucket != bucket:
            continue
        if storage.prefix and not key.startswith(_key_prefix_dir(storage.prefix)):
            continue
        try:
            relative = _local_name_from_key(key, project.ignored_prefix or storage.prefix, original=key)
        except Cveta2Error:
            continue
        current = tuple(root for root in project.roots if root.name == project.current_directory_name)
        found = _find_cached(current, Path(relative))
        if not found:
            continue
        if other := _alternate_key(key, relative, storage.prefix, project.ignored_prefix):
            listed = project.listed_keys
            if listed is None or (key in listed and other in listed):
                ambiguous = True
                continue
            if key not in listed:
                continue
        matches.setdefault(storage.endpoint_url, found)
    return ("", True) if ambiguous or len(matches) > 1 else (next(iter(matches.values()), ""), False)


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


def inspect_publication_media(
    directory: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache]
) -> PublicationMedia:
    """Check local headers after resolving exact paths and keys, including cache copies."""
    by_root = _cached_roots(draft, projects)

    @cache
    def resolve(path: str, uri: str, name: str) -> tuple[str, bool]:
        if found := _local_path(directory, path, name, by_root):
            return found, False
        return _cached_s3_key(uri, name, projects)

    working = draft.annotations.copy()
    references = working.reindex(columns=["image_path", "s3_image_path", "image_name"])
    resolved = tuple(
        resolve(*(value if isinstance(value, str) else "" for value in row))
        for row in references.itertuples(index=False, name=None)
    )
    paths = tuple(path for path, _ in resolved)
    working["image_path"] = list(paths)
    local = inspect_images(
        working, profile="clearml-yolo", options=ValidationOptions(check_images=True), read_image=read_image_header
    )
    facts = []
    for fact in local.rows:
        path, ambiguous = resolved[fact.row_position]
        if path:
            facts.append(fact)
            continue
        issue = Issue(
            code="media_ambiguous" if ambiguous else "media_unreadable",
            message=(
                "The S3 image key cannot be uniquely matched to a CVAT project cache file."
                if ambiguous
                else "No exact image path or S3 key resolves to a file in a declared CVAT project cache."
            ),
            row_position=fact.row_position,
            columns=("image_path", "s3_image_path"),
        )
        facts.append(replace(fact, issues=(issue,)))
    return PublicationMedia(MediaInspection(tuple(facts)), paths, tuple(project.roots for project in projects))
