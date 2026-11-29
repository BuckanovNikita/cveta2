"""Application-owned image retrieval boundary."""

from pathlib import Path, PurePosixPath
from typing import Protocol

from cveta2.application.ports.cache_folders import CacheFolders
from cveta2.domain.models import ProjectAnnotations
from cveta2.domain.storage import CloudStorageInfo, DownloadStats


class ImageReadPort(Protocol):
    """Retrieve project images while preserving per-object transfer outcomes."""

    def download(
        self,
        annotations: ProjectAnnotations,
        target_dir: Path,
        project_cloud_storage: CloudStorageInfo | None = None,
        ignored_prefix: str | None = None,
    ) -> DownloadStats:
        """Retrieve images with per-object statistics."""
        ...

    def sync(
        self,
        cs_info: CloudStorageInfo,
        target_dir: Path,
        ignored_prefix: str | None = None,
    ) -> DownloadStats:
        """Retrieve images with per-object statistics."""
        ...

    def download_to_folders(
        self,
        annotations: ProjectAnnotations,
        folders: CacheFolders,
        relative_dir: PurePosixPath,
        project_cloud_storage: CloudStorageInfo | None = None,
        ignored_prefix: str | None = None,
    ) -> DownloadStats:
        """Retrieve images into *relative_dir* of every shared cache folder."""
        ...

    def sync_to_folders(
        self,
        cs_info: CloudStorageInfo,
        folders: CacheFolders,
        relative_dir: PurePosixPath,
        ignored_prefix: str | None = None,
    ) -> DownloadStats:
        """Retrieve a whole prefix into *relative_dir* of every shared cache folder."""
        ...
