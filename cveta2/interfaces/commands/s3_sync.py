"""Implementation of the ``cveta2 s3-sync`` command."""

from typing import TYPE_CHECKING, NamedTuple

from loguru import logger

from cveta2.composition.configuration import (
    CacheConfig,
    ImageCacheConfig,
    images_cache_dir_from,
    optional_global_config,
    resolve_cache_locations,
)
from cveta2.composition.files import open_cache_folders
from cveta2.composition.workflows import project_cloud_storage
from cveta2.domain.cache_folders import project_images_relpath
from cveta2.domain.errors import CacheFoldersUnavailableError, Cveta2Error
from cveta2.interfaces.commands._bootstrap import open_client
from cveta2.interfaces.commands._helpers import (
    resolve_project_and_cloud_storage,
)

if TYPE_CHECKING:
    import argparse
    from pathlib import Path, PurePosixPath

    from cveta2.application.ports.cache_folders import CacheFolders
    from cveta2.composition.client import CvatClient
    from cveta2.composition.configuration import CacheLocations
    from cveta2.domain.storage import CloudStorageInfo


from cveta2.interfaces.commands._parsers import add_project_arg


def configure_s3_sync(parser: "argparse.ArgumentParser") -> None:
    """Declare the ``s3-sync`` command arguments."""
    add_project_arg(
        parser,
        help_text=(
            "Sync only this project (name from image_cache config). If omitted, syncs every configured project. "
            "Required when the global configuration lists cache_folders."
        ),
    )
    parser.add_argument(
        "--root",
        type=str,
        default=None,
        help=(
            "One-run override of the S3 sync root "
            "(s3://bucket/prefix or a bare prefix). "
            "Takes priority over the sync_roots config section. "
            "Requires --project."
        ),
    )


class SyncTarget(NamedTuple):
    """Where one project's images live locally, and how to lay them out.

    With shared cache folders there is no single directory: the images go to
    *relative_dir* of every folder in *folders*.
    """

    cache_dir: "Path | None"
    ignored_prefix: str | None
    folders: "CacheFolders | None" = None
    relative_dir: "PurePosixPath | None" = None


def _sync_target(
    images: ImageCacheConfig, cache: CacheConfig, project_name: str, project_id: int | None = None
) -> SyncTarget | None:
    settings = cache.for_project(project_name, project_id)
    directory = images_cache_dir_from(images, settings, project_name, project_id)
    return SyncTarget(directory, settings.ignored_prefix) if directory is not None else None


def run_s3_sync(args: "argparse.Namespace") -> None:
    """Run the ``s3-sync`` command."""
    project_filter = args.project.strip() if args.project else None
    if args.root and not project_filter:
        raise Cveta2Error("Ошибка: --root требует явного указания проекта через --project.")

    locations = resolve_cache_locations()
    if not locations.configured:
        failures = _sync_one(project_filter, args.root) if project_filter else _sync_all(args.root)
    elif project_filter:
        failures = _sync_one_to_folders(project_filter, args.root, locations)
    else:
        raise Cveta2Error(
            "Ошибка: заданы общие каталоги кэша (cache_folders) — s3-sync синхронизирует один проект: "
            "укажите --project P."
        )
    if failures:
        raise Cveta2Error("\n".join(failures))


def _sync_one(project_filter: str, sync_root: "str | None") -> list[str]:
    """Sync the explicitly requested project; return its failure, if any."""
    with open_client() as client:
        project_id, project_name, cs_info = resolve_project_and_cloud_storage(
            client, project_filter, sync_root=sync_root
        )
        target = _sync_target(ImageCacheConfig.load(), CacheConfig.load(), project_name, project_id)
        if target is None:
            raise Cveta2Error(
                f"Ошибка: для проекта {project_name!r} не настроен путь "
                f"кэширования изображений.\n"
                f"Добавьте image_cache.{project_name} или cache.images_root "
                f"в конфигурацию (cveta2 setup --images-root PATH или "
                f"cveta2 setup -p <проект> --images-dir PATH)."
            )
        failure = _sync_project(client, project_id, project_name, cs_info, target)
    return [failure] if failure else []


def _storage_root(cs_info: "CloudStorageInfo | None") -> tuple[str, str] | None:
    """Name the bucket and prefix a storage reads, however the prefix was spelled."""
    return (cs_info.bucket, cs_info.prefix.strip("/")) if cs_info is not None else None


def _sync_one_to_folders(project_filter: str, sync_root: "str | None", locations: "CacheLocations") -> list[str]:
    """Sync the requested project into every shared cache folder; return its failure, if any.

    The project's directory is named by the organization the project was
    found in, so an ``ORG/PROJECT`` spec fills that organization's directory.
    """
    with open_client() as client:
        project_id, project_name, cs_info = resolve_project_and_cloud_storage(
            client, project_filter, sync_root=sync_root
        )
        folders = open_cache_folders(locations=locations)
        if folders is None:
            raise CacheFoldersUnavailableError(
                "No shared cache folder in cache_folders can be written; "
                "check permissions and free space: cveta2 doctor"
            )
        folders.require(write=True)
        if sync_root and _storage_root(cs_info) != _storage_root(
            project_cloud_storage(client, project_id, project_name)
        ):
            logger.warning(
                "--root отличается от корня синхронизации проекта: "
                "общие каталоги кэша получат объекты из другого корня."
            )
        relative_dir = project_images_relpath(client.organization or "", project_name, project_id)
        ignored_prefix = CacheConfig.load().for_project(project_name, project_id).ignored_prefix
        target = SyncTarget(None, ignored_prefix, folders, relative_dir)
        failure = _sync_project(client, project_id, project_name, cs_info, target)
    return [failure] if failure else []


def _sync_all(sync_root: "str | None") -> list[str]:
    """Sync every configured project; return the failures of those that had any."""
    images = ImageCacheConfig.load()
    cache = CacheConfig.load()
    projects_to_sync = sorted(
        name for name in images.projects.keys() | cache.projects.keys() if _sync_target(images, cache, name)
    )
    if not projects_to_sync:
        raise Cveta2Error(
            "Ошибка: нет проектов для синхронизации — не настроены ни "
            "image_cache, ни cache.projects.\n"
            "Добавьте секцию image_cache в конфигурацию или запустите: "
            "cveta2 setup --images-root PATH или cveta2 setup -p <проект> --images-dir PATH"
        )

    shared = optional_global_config()
    synced: set[int] = set()
    skipped: list[str] = []
    failures: list[str] = []
    with open_client() as client:
        for project_name in projects_to_sync:
            logger.info(f"--- Синхронизация проекта: {project_name} ---")
            try:
                definition = shared.projects.get(project_name) if shared else None
                selector = str(definition.id) if definition else project_name
                project_id, live_name, cs_info = resolve_project_and_cloud_storage(
                    client, selector, sync_root=sync_root
                )
            except Cveta2Error as e:
                logger.error(f"Проект {project_name!r}: не удалось определить ID — {e}")
                skipped.append(project_name)
                continue

            if project_id in synced:
                continue
            target = _sync_target(images, cache, live_name, project_id)
            if target is None:
                skipped.append(live_name)
                continue
            synced.add(project_id)
            failure = _sync_project(client, project_id, live_name, cs_info, target)
            if failure is None:
                skipped.append(project_name)
            elif failure:
                failures.append(failure)
    if skipped:
        logger.warning(f"Синхронизация неполная: пропущены проекты {skipped}")
    return failures


def _sync_project(
    client: "CvatClient",
    project_id: int,
    project_name: str,
    cs_info: "CloudStorageInfo | None",
    target: "SyncTarget",
) -> str | None:
    """Sync a resolved project and describe any objects it failed to download.

    Returns None when the project has no cloud storage (skipped), an empty
    string when every object is local, and otherwise the error naming the
    storage and the failed count.  The Python API returns the counters
    unchanged; only the command turns failed objects into a failed run.
    """
    if cs_info is None:
        logger.warning(f"Проект {project_name!r}: cloud storage не найден — пропускаем.")
        return None
    if target.folders is not None and target.relative_dir is not None:
        stats = client.sync_project_images_to_folders(
            project_id,
            target.folders,
            target.relative_dir,
            project_cloud_storage=cs_info,
            ignored_prefix=target.ignored_prefix,
        )
    elif target.cache_dir is not None:
        stats = client.sync_project_images(
            project_id,
            target.cache_dir,
            project_cloud_storage=cs_info,
            ignored_prefix=target.ignored_prefix,
        )
    else:
        raise Cveta2Error("s3-sync: the sync target names neither a directory nor shared cache folders")
    logger.info(f"Проект {project_name!r}: {stats.summary()}")
    if not stats.failed:
        return ""
    return (
        f"Ошибка: проект {project_name!r}: не удалось скачать {stats.failed} из {stats.total} "
        f"объектов из s3://{cs_info.bucket}/{cs_info.prefix}. Повторите s3-sync: "
        "скачанные файлы будут пропущены."
    )
