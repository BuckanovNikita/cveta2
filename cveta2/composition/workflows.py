"""Resolve settings and assemble production workflow dependencies."""

import threading
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from functools import partial
from pathlib import Path

from loguru import logger

from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.config.settings import (
    CacheConfig,
    IgnoreConfig,
    SyncRootsConfig,
    is_cache_disabled,
    resolve_images_cache_dir,
)
from cveta2.adapters.execution.concurrency import Workers, run_concurrent
from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.bundle import LocalBundleFiles
from cveta2.adapters.files.manifests import LocalManifestStore
from cveta2.adapters.files.task_output import LocalWorkflowFiles
from cveta2.adapters.s3.folder_task_cache import FolderCacheFactory, FolderTaskCache
from cveta2.adapters.s3.upload import S3UploadStorage
from cveta2.application.client import ApplicationClient
from cveta2.application.ports.cache import CacheInvalidator
from cveta2.application.ports.cache_folders import CacheFolders
from cveta2.application.use_cases import fetch, resolve, task_ops, upload
from cveta2.application.use_cases.fetch_draft import DraftServices, write_fetch_draft
from cveta2.composition.configuration import project_publication
from cveta2.composition.files import open_cache_folders
from cveta2.domain.cache_folders import project_images_relpath
from cveta2.domain.errors import CacheFoldersUnavailableError, Cveta2Error
from cveta2.domain.models import ProjectAnnotations, TaskInfo
from cveta2.domain.partition import PartitionResult
from cveta2.domain.storage import CloudStorageInfo


def fetch_dependencies(
    target: fetch.FetchTarget, options: fetch.FetchOptions, *, organization: str
) -> fetch.FetchDependencies:
    """Resolve settings and assemble fetch effect dependencies.

    *organization* is the session organization the project was resolved in,
    ``""`` for the personal workspace: it names the project's image directory
    inside the shared cache folders.

    Raises ``CacheFoldersUnavailableError`` when the images are meant for the
    shared cache folders and the global configuration lists none: it lost
    ``cache_folders`` after the entry point read it.
    """
    folders = open_cache_folders(options.config_path, stale_hint=options.skip_validation)
    if folders is None:
        if options.images_to_cache_folders:
            # Going on would download nothing and leave every image_path empty.
            raise CacheFoldersUnavailableError(
                "No shared cache folder in cache_folders can be read; check that the disks are mounted: cveta2 doctor"
            )
        images_relpath = None
    else:
        images_relpath = project_images_relpath(organization, target.project_name, target.project_id)
    return fetch.FetchDependencies(
        caches=FolderCacheFactory(),
        files=LocalWorkflowFiles(),
        runner=run_concurrent,
        clock=time.monotonic,
        lock_factory=threading.Lock,
        cache_settings=CacheConfig.load(options.config_path).for_project(target.project_name, target.project_id),
        cache_enabled=not is_cache_disabled(),
        cvat_workers=Workers.cvat,
        cache_folders=folders,
        images_relpath=images_relpath,
    )


def fetch_project(client: ApplicationClient, target: fetch.FetchTarget, options: fetch.FetchOptions) -> PartitionResult:
    """Run a project fetch using configured production adapters, then write its draft ``dataset.yaml``.

    The publication settings are read before the fetch, so a broken
    configuration stops it before any CVAT work. The draft step only warns.
    """
    publication = project_publication(target.project_id, config_path=options.config_path)
    deps = fetch_dependencies(target, options, organization=client.organization or "")
    partition = fetch.fetch_project(client, target, options, deps=deps)
    images_dir: Path | list[Path] | None = options.images_dir
    if options.images_to_cache_folders and deps.cache_folders is not None and deps.images_relpath is not None:
        # Every configured folder, usable now or not: the draft is read on other machines too.
        images_dir = [root.joinpath(*deps.images_relpath.parts) for root in deps.cache_folders.roots]
    write_fetch_draft(
        target.output_dir,
        partition.dataset,
        project_name=target.project_name,
        publication=publication,
        storage=target.cs_info,
        images_dir=images_dir,
        services=DraftServices(LocalBundleFiles(), HttpClassApi()),
    )
    return partition


def fetch_selected_tasks(
    client: ApplicationClient, target: fetch.FetchTarget, options: fetch.FetchOptions
) -> ProjectAnnotations:
    """Fetch selected tasks using configured production adapters."""
    deps = fetch_dependencies(target, options, organization=client.organization or "")
    return fetch.fetch_selected_tasks(client, target, options, deps=deps)


def load_ignore_sets(
    project_name: str, config_path: Path | None = None, *, project_id: int | None = None
) -> tuple[set[int] | None, set[int] | None]:
    """Resolve ignored and silent task IDs from project configuration."""
    ignore_cfg = IgnoreConfig.load(config_path)
    keys = ignore_cfg.project_keys(project_name, project_id)
    if not keys:
        return None, None
    key = keys[0]
    ignored_ids = ignore_cfg.get_ignored_tasks(key)
    if not ignored_ids:
        return None, None
    silent_ids = ignore_cfg.get_silent_task_ids(key)
    return set(ignored_ids), silent_ids or None


def invalidate_local_entry(  # noqa: PLR0913 - the public call plus the command's folder set
    project_id: int,
    task_id: int,
    project_name: str,
    cs_info: CloudStorageInfo | None = None,
    *,
    config_path: Path | None = None,
    folders: CacheFolders | None = None,
) -> None:
    """Invalidate local state and the enabled remote cache mirror.

    *config_path* selects the configuration file whose cache settings name
    the entry, the same file a fetch with that path writes through. With
    shared cache folders the entry is removed from every folder: *folders*
    is the command's folder set, and without it the folders are opened
    from that configuration here, with the stale-entries hint for a folder
    that cannot be cleared because it is unavailable or read-only.
    It runs after a successful remote write, so expected failures warn and
    never raise: a broken mirror still drops the local entry, and cache
    settings that cannot be read still clear the folders the command opened.
    Each warning says what was cleared and what was not.
    """
    try:
        settings = CacheConfig.load(config_path).for_project(project_name, project_id)
        if folders is None:
            folders = open_cache_folders(config_path, stale_hint=True)
    except (Cveta2Error, OSError) as error:
        if folders is None:
            logger.warning(f"Кэш задачи {task_id} не очищен: не удалось прочитать настройки кэша ({error}).")
            return
        # Clearing the command's folders needs no settings; only the S3 mirror does.
        FolderTaskCache(folders, project_id).invalidate(task_id)
        logger.warning(
            f"Кэш задачи {task_id} очищен только в общих каталогах кэша: не удалось прочитать настройки кэша "
            f"({error}); кэш аннотаций в S3, если он настроен, не очищен."
        )
        return
    factory = FolderCacheFactory()
    try:
        cache = factory.create(project_id, cs_info, settings, local_only=is_cache_disabled(), folders=folders)
    except Cveta2Error as error:
        if folders is None:
            logger.warning(f"S3-кэш задачи {task_id} не очищен: {error} — очищен только локальный кэш.")
        else:
            logger.warning(f"S3-кэш задачи {task_id} не очищен: {error} — очищены только общие каталоги кэша.")
        cache = factory.create(project_id, None, settings, local_only=True, folders=folders)
    cache.invalidate(task_id)


def _cache_invalidator(config_path: Path | None, folders: CacheFolders | None = None) -> CacheInvalidator:
    """Bind cache invalidation to the selected configuration file and the command's shared cache folders."""
    if folders is not None:
        return partial(invalidate_local_entry, config_path=config_path, folders=folders)
    if config_path is None:
        return invalidate_local_entry
    return partial(invalidate_local_entry, config_path=config_path)


def check_cache_folders_before_task_write(config_path: Path | None = None) -> CacheFolders | None:
    """Open the shared cache folders of a command that changes a task, before its first CVAT write.

    Returns nothing when no folder is configured. Raises
    ``CacheFoldersUnavailableError`` when none can be read; a folder that is
    unavailable or read-only only gets the stale-entries warning.
    """
    folders = open_cache_folders(config_path, stale_hint=True)
    if folders is None:
        return None
    folders.require(write=False)
    return folders


def _checked_cache_folders(config_path: Path | None) -> CacheFolders | None:
    """Check the shared cache folders for a call that changes a task and invalidates its cache on exit.

    Only folders that cannot be read stop the call. A configuration that
    cannot be loaded stops nothing here, as before the folders existed: the
    invalidation on exit reports it with its own warning.
    """
    try:
        return check_cache_folders_before_task_write(config_path)
    except CacheFoldersUnavailableError:
        raise
    except (Cveta2Error, OSError):
        return None


def upload_dependencies(
    *,
    config_path: Path | None = None,
    sleep: Callable[[float], None] = time.sleep,
    folders: CacheFolders | None = None,
) -> upload.UploadDependencies:
    """Assemble production upload staging and recovery dependencies."""
    return upload.UploadDependencies(
        storage=S3UploadStorage(),
        files=LocalWorkflowFiles(),
        manifests=LocalManifestStore(),
        invalidate=_cache_invalidator(config_path, folders),
        sleep=sleep,
    )


def upload_cvat_dataset(
    client: ApplicationClient,
    request: upload.UploadRequest,
    *,
    config_path: Path | None = None,
    folders: CacheFolders | None = None,
) -> upload.UploadOutcome:
    """Run an upload using configured production adapters.

    *folders* is the folder set a caller already checked for this command;
    without it the shared cache folders are checked here, before the upload.
    """
    if folders is None:
        folders = _checked_cache_folders(config_path)
    dependencies = upload_dependencies(config_path=config_path, folders=folders)
    annotations = request.plan.annotations
    review = "issue_state" in annotations.columns and annotations["issue_state"].eq("new").any()
    if review:
        dependencies = replace(dependencies, phase=phase)
    with phase(f"Загрузка результатов проверки в CVAT ({request.task_name})") if review else nullcontext():
        return upload.upload_dataset(client, request, deps=dependencies)


def read_exclude_names(in_progress_path: str | None) -> set[str]:
    """Read excluded frame names from the optional CSV."""
    return upload.read_exclude_names(in_progress_path, files=LocalWorkflowFiles())


def build_search_dirs(  # noqa: PLR0913 - the search inputs of both configuration forms
    image_dirs: Sequence[str | Path] | str | Path | None,
    project_name: str,
    *,
    project_id: int | None = None,
    config_path: Path | None = None,
    organization: str | None = None,
    folders: CacheFolders | None = None,
) -> list[Path]:
    """Resolve explicit and configured local image search roots.

    With *folders* (the command's shared cache folders) the explicit
    directories are followed by the project's image directory in every
    readable folder, in list order, and the personal image directories are
    not searched. *organization* ``""`` is the personal workspace; ``None``
    takes the organization of the global configuration.
    """
    if isinstance(image_dirs, (str, Path)):
        image_dirs = [image_dirs]
    resolved = [Path(directory).resolve() for directory in image_dirs or []]
    if folders is None:
        return upload.build_search_dirs(
            resolved,
            project_name,
            cache_dir=resolve_images_cache_dir(project_name, config_path, project_id),
        )
    if project_id is None:
        raise ValueError("build_search_dirs: project_id is required with shared cache folders")
    if organization is None:
        organization = resolve_cache_locations(config_path).organization
    relative = project_images_relpath(organization, project_name, project_id)
    return upload.build_search_dirs(
        resolved, project_name, cache_dir=[root.joinpath(*relative.parts) for root in folders.readable()]
    )


def project_cloud_storage(
    client: ApplicationClient,
    project_id: int,
    project_name: str,
    root: str | None = None,
    *,
    config_path: Path | None = None,
) -> CloudStorageInfo | None:
    """Resolve project storage and configured sync-root overrides."""
    roots = SyncRootsConfig.load(config_path) if not root else None
    configured_root = roots.get_root(project_name, project_id) if roots else None
    return resolve.project_cloud_storage(client, project_id, project_name, root, configured_root=configured_root)


def apply_sync_root_override(
    project_name: str,
    cs_info: CloudStorageInfo | None,
    explicit_root: str | None = None,
    *,
    config_path: Path | None = None,
) -> CloudStorageInfo | None:
    """Apply explicit or configured project storage root policy."""
    configured_root = None if explicit_root else SyncRootsConfig.load(config_path).get_root(project_name)
    return resolve.apply_sync_root_override(project_name, cs_info, explicit_root, configured_root=configured_root)


def resolved_task(
    client: ApplicationClient,
    project_id: int,
    project_name: str,
    task: int | str,
    *,
    config_path: Path | None = None,
) -> AbstractContextManager[TaskInfo]:
    """Resolve a task and invalidate its cache, as *config_path* selects it, on exit.

    The shared cache folders are checked first, before anything reaches CVAT.
    """
    folders = _checked_cache_folders(config_path)
    return task_ops.resolved_task(
        client, project_id, project_name, task, invalidate=_cache_invalidator(config_path, folders)
    )
