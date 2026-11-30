"""Implementation of the ``cveta2 s3-sync`` command."""

from typing import TYPE_CHECKING

from loguru import logger

from cveta2.composition.configuration import CacheConfig
from cveta2.composition.files import open_cache_folders
from cveta2.composition.workflows import project_cloud_storage
from cveta2.domain.cache_folders import project_images_relpath
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.commands._bootstrap import open_client
from cveta2.interfaces.commands._helpers import (
    resolve_project_and_cloud_storage,
)

if TYPE_CHECKING:
    import argparse

    from cveta2.domain.storage import CloudStorageInfo


from cveta2.interfaces.commands._parsers import add_project_arg


def configure_s3_sync(parser: "argparse.ArgumentParser") -> None:
    """Declare the ``s3-sync`` command arguments."""
    add_project_arg(
        parser,
        help_text="Project ID or name to synchronize into the configured shared cache folders.",
    )
    parser.add_argument(
        "--root",
        type=str,
        default=None,
        help=(
            "One-run override of the S3 sync root "
            "(s3://bucket/prefix or a bare prefix). "
            "Takes priority over the project definition's sync_root. "
            "Requires --project."
        ),
    )


def run_s3_sync(args: "argparse.Namespace") -> None:
    """Run the ``s3-sync`` command."""
    project_filter = args.project.strip() if args.project else None
    if args.root and not project_filter:
        raise Cveta2Error("Ошибка: --root требует явного указания проекта через --project.")

    folders = open_cache_folders()
    if folders is None:
        raise Cveta2Error("Укажите cache_folders в общей конфигурации и подключите её через cveta2 setup.")
    if not project_filter:
        raise Cveta2Error("Для синхронизации в общие каталоги кэша (cache_folders) укажите --project P.")
    folders.require(write=True)
    with open_client() as client:
        project_id, project_name, cs_info = resolve_project_and_cloud_storage(
            client, project_filter, sync_root=args.root
        )
        if args.root and _storage_root(cs_info) != _storage_root(
            project_cloud_storage(client, project_id, project_name)
        ):
            logger.warning(
                "--root отличается от корня синхронизации проекта: "
                "общие каталоги кэша получат объекты из другого корня."
            )
        if cs_info is None:
            logger.warning(f"Проект {project_name!r}: cloud storage не найден — пропускаем.")
            return
        stats = client.sync_project_images_to_folders(
            project_id,
            folders,
            project_images_relpath(client.organization or "", project_name, project_id),
            project_cloud_storage=cs_info,
            ignored_prefix=CacheConfig.load().for_project(project_name, project_id).ignored_prefix,
        )
        logger.info(f"Проект {project_name!r}: {stats.summary()}")
        if stats.failed:
            raise Cveta2Error(
                f"Ошибка: проект {project_name!r}: не удалось скачать {stats.failed} из {stats.total} "
                f"объектов из s3://{cs_info.bucket}/{cs_info.prefix}. Повторите s3-sync: "
                "скачанные файлы будут пропущены."
            )


def _storage_root(cs_info: "CloudStorageInfo | None") -> tuple[str, str] | None:
    """Name the bucket and prefix a storage reads, however the prefix was spelled."""
    return (cs_info.bucket, cs_info.prefix.strip("/")) if cs_info is not None else None
