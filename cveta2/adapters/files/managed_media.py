"""Resolve project cache mirrors and inspect external managed dataset images."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from PIL import Image

from cveta2.adapters.files.dataset import first_image_holder
from cveta2.adapters.files.image_search import cache_project_dirs, cache_project_key
from cveta2.adapters.files.media import inspect_images, read_image_details
from cveta2.domain.cache_folders import IMAGES_SUBDIR, project_images_relpath
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.publication import PublicationMedia
from cveta2.domain.managed.snapshot import ObservedProject
from cveta2.domain.verification.models import Issue, MediaInspection, MediaRowFact, ValidationOptions

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from cveta2.domain.managed.publication import PublicationDraft


def _project_mirrors(draft: PublicationDraft, cache_folders: Sequence[Path]) -> tuple[tuple[Path, ...], ...]:
    mirrors: dict[str, list[Path]] = {}
    for folder in cache_folders:
        for key, path in cache_project_dirs(folder / IMAGES_SUBDIR):
            mirrors.setdefault(key, []).append(path)
    keys = []
    for source in draft.snapshot.sources:
        if isinstance(source, ObservedProject):
            project = project_images_relpath(source.organization or "", "_", source.project_id)
            keys.append(cache_project_key(project.parent.name, project.name))
    unscoped = []
    for value in draft.definition.images.local_root:
        root = Path(value)
        if root.parent.parent.name == IMAGES_SUBDIR:
            key = cache_project_key(root.parent.name, root.name)
            mirrors.setdefault(key, []).append(root)
        else:
            unscoped.append((root,))
    # A recorded path may refer to an unavailable publisher cache. Put it
    # after current mirrors so it can identify the exact relative image path
    # without changing configured mirror precedence.
    groups = [tuple(dict.fromkeys(mirrors[key])) for key in dict.fromkeys((*keys, *mirrors)) if key in mirrors]
    return (*groups, *unscoped)


def _local_path(raw: object, directory: Path, mirrors: tuple[tuple[Path, ...], ...]) -> str:
    if not isinstance(raw, str) or not raw or "://" in raw:
        return ""
    try:
        path = directory / Path(raw).expanduser()
        if path.is_file():
            return str(path)
        for group in mirrors:
            for root in group:
                if path.is_relative_to(root) and path != root:
                    relative = str(path.relative_to(root))
                    if found := first_image_holder(group, relative, original=relative):
                        return found
    except (OSError, RuntimeError, ValueError):
        return ""
    return ""


def _remote_uri(raw: object, name: object) -> str | None:
    if not isinstance(raw, str) or not raw.startswith("s3://") or not isinstance(name, str):
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if (
        not parts.netloc
        or parts.netloc != parts.hostname
        or any(char in raw for char in "?#")
        or parts.path.rsplit("/", 1)[-1] != name
        or not name
    ):
        return None
    return raw


def _inspect_external(uri: str, position: int, read_external: Callable[[str], bytes]) -> MediaRowFact:
    try:
        size, image_format = read_image_details(BytesIO(read_external(uri)))
    except (ManagedDatasetError, OSError, Image.DecompressionBombError, SyntaxError, ValueError) as error:
        message = (
            str(error)
            if isinstance(error, ManagedDatasetError)
            else f"Cannot inspect external image ({type(error).__name__})."
        )
        issue = Issue(
            code="media_unreadable",
            message=message,
            row_position=position,
            columns=("s3_image_path",),
        )
        return MediaRowFact(position, canonical_path=uri, issues=(issue,))
    return MediaRowFact(position, canonical_path=uri, size=size, image_format=image_format)


def _at_position(fact: MediaRowFact, position: int) -> MediaRowFact:
    issues = tuple(issue.model_copy(update={"row_position": position}) for issue in fact.issues)
    return replace(fact, row_position=position, issues=issues)


def inspect_publication_media(
    directory: Path, draft: PublicationDraft, cache_folders: Sequence[Path], read_external: Callable[[str], bytes]
) -> PublicationMedia:
    """Reuse local image inspection and read each missing S3 image once."""
    mirrors = _project_mirrors(draft, cache_folders)
    working = draft.annotations.copy()
    paths = tuple(_local_path(raw, directory, mirrors) for raw in working.reindex(columns=["image_path"])["image_path"])
    working["image_path"] = list(paths)
    local = inspect_images(working, profile="clearml-yolo", options=ValidationOptions(check_images=True))
    if not local.rows:
        return PublicationMedia(local, paths, mirrors)
    uri_rows = working.reindex(columns=["s3_image_path", "image_name"]).itertuples(index=False, name=None)
    cached: dict[str, MediaRowFact] = {}
    facts: list[MediaRowFact] = []
    for fact, (uri_value, name) in zip(local.rows, uri_rows, strict=True):
        position = fact.row_position
        uri = _remote_uri(uri_value, name) if fact.size is None else None
        if uri is None:
            facts.append(fact)
            continue
        if uri not in cached:
            cached[uri] = _inspect_external(uri, position, read_external)
        facts.append(_at_position(cached[uri], position))
    return PublicationMedia(MediaInspection(tuple(facts)), paths, mirrors)
