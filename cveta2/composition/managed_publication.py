"""Connect managed publication to file, image and ClearML adapters."""

from __future__ import annotations

import sys
from contextlib import ExitStack, contextmanager, redirect_stdout
from dataclasses import dataclass, field, replace
from functools import partial
from threading import RLock
from typing import TYPE_CHECKING

from loguru import logger

from cveta2.adapters.clearml.bundle import ClearMLStore, ManagedPublishRequest
from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.config.settings import CacheConfig
from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.cache_folders import FolderImageStore
from cveta2.adapters.files.image_search import cache_project_dirs, cache_project_key
from cveta2.adapters.files.managed_images import matching_image_roots
from cveta2.adapters.files.managed_media import inspect_publication_media, look_for_publication_media
from cveta2.adapters.files.managed_publication import (
    read_publication_draft,
    read_publication_parent,
    write_publication_preview,
)
from cveta2.adapters.files.managed_publish_state import LocalPublishState
from cveta2.adapters.s3.download import S3Syncer
from cveta2.adapters.s3.errors import s3_failures_as_errors
from cveta2.application.ports.managed_publication import PublicationServices, PublishServices
from cveta2.application.use_cases.managed_publication import preview_publication as preview
from cveta2.application.use_cases.managed_publication import publish_dataset as publish
from cveta2.composition.client import CvatClient
from cveta2.composition.files import open_cache_folders
from cveta2.composition.workflows import project_cloud_storage
from cveta2.domain.cache_folders import IMAGES_SUBDIR, project_images_relpath
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.publication import MediaLookup, PublicationImageCache
from cveta2.domain.managed.snapshot import ObservedProject

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from pathlib import Path

    from cveta2.application.ports.cache_folders import CacheFolders
    from cveta2.domain.bundle.models import Publication
    from cveta2.domain.configuration.models import ClearMLDestination
    from cveta2.domain.managed.publication import (
        ManagedPublicationPreview,
        PendingPublication,
        PublicationDraft,
        PublicationMedia,
        PublicationParent,
    )

_CLEARML_CONSOLE = RLock()


@contextmanager
def _clearml_console() -> Iterator[None]:
    # Dataset.create logs to stdout without a per-call setting. Keep the
    # redirect local to SDK calls and serialize our overlapping redirects.
    with _CLEARML_CONSOLE, redirect_stdout(sys.stderr):
        yield


def _read_parent(destination: ClearMLDestination, expected: str | None) -> PublicationParent | None:
    store = ClearMLStore()
    with _clearml_console():
        parent = store.latest(destination.project, destination.dataset)
    found = parent.dataset_id if parent else None
    if found != expected:
        raise ManagedDatasetError("The latest finalized ClearML version differs from the draft's expected parent.")
    if parent is None:
        return None
    metadata = parent.metadata_path
    with _clearml_console():
        annotations = store.parent_file(parent, "dataset.csv")
    if metadata is None or annotations is None:
        raise ManagedDatasetError("The expected ClearML parent lacks managed metadata or annotations.")
    read = read_publication_parent(metadata, annotations)
    if (read.definition.clearml.project, read.definition.clearml.dataset) != (destination.project, destination.dataset):
        raise ManagedDatasetError("The expected ClearML parent metadata belongs to a different dataset.")
    return read


def _describe_project(
    client: CvatClient | None, source: ObservedProject, settings: CacheConfig
) -> PublicationImageCache:
    project_id = source.project_id
    relative = project_images_relpath(source.organization or "", "_", project_id)
    cache = PublicationImageCache(cache_project_key(relative.parent.name, relative.name), (), None, None)
    if client is None:
        return cache
    if client.host.rstrip("/") != source.host.rstrip("/") or client.organization != source.organization:
        logger.warning(f"Проект CVAT {project_id}: текущий сервер или организация отличаются от снимка источника.")
        return cache
    try:
        project = client.get_project(project_id)
        relative = project_images_relpath(client.organization or "", project.name, project_id)
        cache = replace(cache, current_directory=relative)
        storage = project_cloud_storage(client, project_id, project.name)
        if storage is None:
            logger.warning(f"Проект CVAT {project_id}: cloud storage не найден — пропускаем синхронизацию.")
            return cache
        ignored_prefix = settings.for_project(project.name, project_id).ignored_prefix
        cache = replace(cache, storage=storage, ignored_prefix=ignored_prefix)
    except (Cveta2Error, OSError) as error:
        logger.warning(f"Проект CVAT {project_id}: синхронизация кэша изображений не завершена: {error}")
    return cache


def _sync_project(project_id: int, cache: PublicationImageCache, folders: CacheFolders) -> PublicationImageCache:
    if not cache.syncable or cache.storage is None or cache.current_directory is None:
        return cache

    def record_keys(keys: Iterable[str]) -> None:
        nonlocal cache
        cache = replace(cache, listed_keys=frozenset(keys))

    try:
        store = FolderImageStore(folders, cache.current_directory)
        syncer = S3Syncer.for_folders(store, ignored_prefix=cache.ignored_prefix)
        with s3_failures_as_errors():
            stats = syncer.sync(cache.storage, on_listed=record_keys if cache.ignored_prefix else None)
        if stats.failed:
            logger.warning(f"Проект CVAT {project_id}: синхронизация кэша изображений: {stats.summary()}")
    except (Cveta2Error, OSError) as error:
        logger.warning(f"Проект CVAT {project_id}: синхронизация кэша изображений не завершена: {error}")
    return cache


def _with_roots(
    caches: Sequence[PublicationImageCache], folders: CacheFolders, warned: set[Path]
) -> tuple[PublicationImageCache, ...]:
    directories: dict[str, list[Path]] = {cache.key: [] for cache in caches}
    for folder in folders.readable():
        for key, path in cache_project_dirs(folder / IMAGES_SUBDIR, warned=warned):
            if key in directories:
                directories[key].append(path)
    return tuple(replace(cache, roots=tuple(directories[cache.key])) for cache in caches)


@dataclass
class _MediaSession:
    """One publication check's CVAT session, folder set and described projects."""

    directory: Path
    draft: PublicationDraft
    sources: tuple[ObservedProject, ...]
    folders: CacheFolders
    settings: CacheConfig
    stack: ExitStack
    _caches: tuple[PublicationImageCache, ...] | None = field(init=False, default=None)
    # The look's discovered directories and the folders readable when they were discovered.
    _looked: tuple[tuple[Path, ...], tuple[PublicationImageCache, ...]] | None = field(init=False, default=None)
    # Directories whose discovery warning this check already logged: the look and inspect both discover.
    _warned: set[Path] = field(init=False, default_factory=set)

    def describe(self) -> tuple[PublicationImageCache, ...]:
        """Open the CVAT session once and describe every declared project in order."""
        if self._caches is None:
            client = None
            try:
                client = self.stack.enter_context(CvatClient())
            except (Cveta2Error, OSError) as error:
                logger.warning(f"Синхронизация кэша изображений CVAT недоступна: {error}")
            self._caches = tuple(_describe_project(client, source, self.settings) for source in self.sources)
        return self._caches

    def look(self) -> MediaLookup:
        """Look for the draft's images in the folders; a failed look warns and reports a miss."""
        caches = self.describe()
        readable = self.folders.readable()
        try:
            rooted = _with_roots(caches, self.folders, self._warned)
            self._looked = (readable, rooted)
            lookup = look_for_publication_media(self.directory, self.draft, rooted, self.folders)
        except (Cveta2Error, OSError, ValueError) as error:  # a path a folder look rejects, such as one with NUL
            logger.warning(f"Поиск изображений в кэше не завершён: {error}")
            return MediaLookup(images=0, lacking=1, needs_listing=0)
        self._report(lookup)
        return lookup

    def _report(self, lookup: MediaLookup) -> None:
        for source, count in zip(self.sources, lookup.unavailable, strict=True):
            if count:
                logger.warning(
                    f"Проект CVAT {source.project_id}: {count} изображений датасета нет в доступных копиях, "
                    "и ни один общий каталог кэша не может их принять."
                )
        if lookup.lacking:
            logger.info(
                f"В общих каталогах кэша не хватает {lookup.lacking} из {lookup.images} изображений датасета — "
                "синхронизируем кэш проектов CVAT."
            )
        elif lookup.needs_listing:
            logger.info(
                f"Для {lookup.needs_listing} изображений датасета нужен список объектов S3 — "
                "синхронизируем кэш проектов CVAT."
            )
        elif lookup.images and not any(lookup.unavailable):
            logger.info(
                f"Все {lookup.images} изображений датасета уже есть в общих каталогах кэша — синхронизация не нужна."
            )

    def sync(self) -> None:
        """Sync the full sync root of every declared project and keep what the sync recorded."""
        caches = self.describe()
        self._looked = None
        self._caches = tuple(
            _sync_project(source.project_id, cache, self.folders)
            for source, cache in zip(self.sources, caches, strict=True)
        )

    def inspect(self) -> PublicationMedia:
        """Inspect the rows against the stored caches and the folders readable now.

        Without a sync and with the same readable folders as at the look, the
        directories the look discovered are used again. Discovering again
        after a sync still reports each directory that cannot be listed once.
        """
        if self._looked is not None and self._looked[0] == self.folders.readable():
            caches = self._looked[1]
        else:
            caches = _with_roots(self.describe(), self.folders, self._warned)
        return _inspect_media(self.directory, self.draft, caches)


@contextmanager
def _media_sources(directory: Path, draft: PublicationDraft) -> Iterator[_MediaSession]:
    projects = tuple(source for source in draft.snapshot.sources if isinstance(source, ObservedProject))
    if not projects:
        raise ManagedDatasetError("Publication check requires a declared CVAT project source for its image cache.")
    locations = resolve_cache_locations()
    folders = open_cache_folders(locations=locations)
    if folders is None:
        raise ManagedDatasetError("Publication check requires shared cache_folders. Configure them with cveta2 setup.")
    if not folders.writable():
        logger.warning("Общие каталоги кэша недоступны на запись — проверяем доступные локальные изображения.")
    settings = CacheConfig.load()
    with ExitStack() as stack:
        yield _MediaSession(directory, draft, projects, folders, settings, stack)


def _inspect_media(
    directory: Path, draft: PublicationDraft, caches: Sequence[PublicationImageCache]
) -> PublicationMedia:
    return inspect_publication_media(directory, draft, caches)


def preview_publication(
    directory: Path, output: Path | None = None, *, force_resplit: bool = False
) -> ManagedPublicationPreview:
    """Revalidate the draft and prepare a local preview using production adapters."""
    services = PublicationServices(
        read_draft=partial(read_publication_draft, phase=phase),
        read_parent=_read_parent,
        media_sources=_media_sources,
        matching_roots=matching_image_roots,
        write_preview=partial(write_publication_preview, phase=phase),
        phase=phase,
    )
    return preview(directory, output, services, force_resplit=force_resplit)


def _request(directory: Path, receipt: PendingPublication) -> ManagedPublishRequest:
    return ManagedPublishRequest(
        receipt.destination, receipt.expected_parent, directory, receipt.manifest, receipt.child_id
    )


def _reconcile_child(directory: Path, receipt: PendingPublication) -> Publication | None:
    with _clearml_console():
        return ClearMLStore().reconcile_managed(_request(directory, receipt), phase=phase)


def _upload_child(directory: Path, receipt: PendingPublication, record: Callable[[str | None], None]) -> Publication:
    with _clearml_console():
        return ClearMLStore().publish_managed(_request(directory, receipt), record_pending=record, phase=phase)


def publish_dataset(directory: Path, *, force_resplit: bool = False) -> Publication:
    """Publish the current files or reconcile an outstanding ClearML request."""
    services = PublishServices(LocalPublishState(), preview_publication, _reconcile_child, _upload_child, phase)
    return publish(directory, services, force_resplit=force_resplit)
