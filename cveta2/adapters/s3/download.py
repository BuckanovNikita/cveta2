"""Download project images from S3 cloud storage attached to CVAT.

When *project_cloud_storage* is provided, all images (including images without
annotations) are downloaded from that storage by name lookup; task
``source_storage`` is not used. When *project_cloud_storage* is None, all
pending images are counted as failed. Already-cached files are skipped.

A downloader or syncer built with ``for_folders`` fills the shared cache
folders instead of one directory: a file some folder holds is copied into
the folders lacking it without contacting S3, and a file no folder holds is
downloaded once and written to every writable folder.
"""

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal, NamedTuple

from botocore.exceptions import ClientError
from loguru import logger

from cveta2.adapters.execution.concurrency import Workers, run_concurrent
from cveta2.adapters.execution.retry import network_retry
from cveta2.adapters.files.materialization import _confined_destination
from cveta2.adapters.files.shared import ensure_shared_dir, replace_shared_bytes
from cveta2.adapters.s3.errors import s3_operation
from cveta2.adapters.s3.types import Transfer
from cveta2.adapters.s3.utils import (
    _NOT_FOUND_CODES,
    S3_TRANSFER_ERRORS,
    _should_retry_s3,
    list_s3_objects,
    make_s3_client,
    run_s3_transfers,
    s3_get_bytes,
)
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.paths import (
    _canonical_frame_key,
    _local_name_from_key,
    _validate_relative_key,
    names_with_basename_fallback,
    strip_key_prefix,
)
from cveta2.domain.storage import CloudStorageInfo, DownloadStats

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from pathlib import Path
    from typing import Self

    from cveta2.adapters.files.cache_folders import FolderImageStore, FolderLook
    from cveta2.adapters.s3.types import S3Client
    from cveta2.domain.models import AnnotationRecord, DeletedImage, ProjectAnnotations


class _ProgressLabels(NamedTuple):
    """Caption and unit noun of one transfer batch's progress bar."""

    desc: "str"
    unit: "str"


_PROJECT_STORAGE_PROGRESS = _ProgressLabels("Downloading from project storage", "img")
_S3_SYNC_PROGRESS = _ProgressLabels("Syncing from S3", "file")

_MISSING_PREVIEW_LIMIT = 10
"""How many not-found image names the warning lists before collapsing the rest."""

_DIRECT_KEY_PROBE_LIMIT = 2000
"""Above this many pending images, list the prefix before downloading.

Small batches download their canonical key immediately; only a missing response
pays for the whole-prefix listing and basename fallback.
"""


def _resembles_sibling_key(frame: str, prefix: str) -> bool:
    """Check whether a relative frame resembles a key in a similarly named sibling folder."""
    return bool(prefix and "/" in frame and frame.startswith(prefix) and not frame.startswith(f"{prefix}/"))


def _lookup_name(record: "AnnotationRecord | DeletedImage", prefix: str) -> str:
    """Keep a suspected sibling distinct from a project frame sharing its basename."""
    frame = record.frame_path
    return frame if frame and _resembles_sibling_key(frame, prefix) else record.image_name


_Presence = Literal["cached", "copied", "pending", "failed"]
"""What the shared cache folders make of one file before S3 is contacted."""


class _FolderCheck(NamedTuple):
    """The presence outcome of one file; a pending file comes with its first destination."""

    outcome: "_Presence"
    path: "Path | None" = None


def _check_folders(store: "FolderImageStore", local_name: "str") -> "_FolderCheck":
    """Apply the presence rule of the shared cache folders to one file.

    A file some folder holds is copied into the folders lacking it; it then
    counts as copied, or as cached when every folder already held it or no
    copy succeeded. A file no folder could give is pending for S3 while a
    folder can take it, and failed otherwise: that includes a file held
    only by copies this user cannot read while no folder lacks it, which
    never becomes an ``image_path`` either.
    """
    holders, lacking = store.presence(local_name)
    if holders:
        if not lacking:
            return _FolderCheck("cached" if store.can_read(local_name, holders) else "failed")
        copy = store.copy_from(local_name, holders, lacking)
        if copy != "unreadable":
            return _FolderCheck("copied" if copy == "copied" else "cached")
    if not lacking:
        return _FolderCheck("failed")
    return _FolderCheck("pending", store.destination(lacking[0], local_name))


def _check_all_folders(store: "FolderImageStore", local_names: "Sequence[str]", unit: "str") -> "list[_FolderCheck]":
    """Check every name against the folders, as many at a time as S3 transfers run.

    On a network disk each look is a round-trip and each copy a transfer.
    The counters are the caller's to update: nothing here runs them in a worker.
    """
    outcomes = run_concurrent(
        local_names,
        lambda local_name: _check_folders(store, local_name),
        max_workers=Workers.s3,
        catch=(),
        desc="Checking shared cache folders",
        unit=unit,
    )
    return [outcome for outcome in outcomes if not isinstance(outcome, Exception)]


def look_in_folders(store: "FolderImageStore", local_names: "Sequence[str]") -> "list[FolderLook]":
    """Look for every name in the folders as :func:`_check_all_folders` checks them, but never copy.

    The looks run as many at a time as the sync's folder checks, because on
    a network disk each one is a round-trip. Results line up with *local_names*.
    """
    outcomes = run_concurrent(
        local_names,
        store.look,
        max_workers=Workers.s3,
        catch=(),
        desc="Checking shared cache folders",
        unit="img",
    )
    return [outcome for outcome in outcomes if not isinstance(outcome, Exception)]


def _count_check(stats: "DownloadStats", outcome: "_Presence") -> "None":
    """Add one settled presence outcome to *stats*; a pending file is counted by its download."""
    if outcome == "cached":
        stats.cached += 1
    elif outcome == "copied":
        stats.copied += 1
    elif outcome == "failed":
        stats.failed += 1


def _download_pending(  # noqa: PLR0913, PLR0917
    s3_client: "S3Client",
    bucket: "str",
    pending: "list[Transfer]",
    stats: "DownloadStats",
    progress: "_ProgressLabels",
    transfer: "Callable[[Transfer], None] | None" = None,
) -> "None":
    """Download *pending* transfers, adding the outcome counts to *stats*.

    *transfer* replaces the download of one object into ``Transfer.path``.
    """
    ok, failed = run_s3_transfers(
        pending,
        transfer or (lambda t: _download_one_s3(s3_client, bucket, t.key, t.path)),
        lambda t: f"{t.name} (key={t.key})",
        desc=progress.desc,
        unit=progress.unit,
    )
    stats.downloaded += ok
    stats.failed += failed


class ImageDownloader:
    """Download project images from S3 into a user-specified directory.

    By default images are saved flat as ``target_dir / image_name``.
    With *ignored_prefix* set (the ``cache.projects.<name>.ignored_prefix``
    setting), the local layout mirrors the S3 key below that prefix, so
    subfolders are preserved.

    :meth:`for_folders` builds a downloader that keeps the same layout in
    the shared cache folders of a store instead of in one directory.
    """

    _store: "FolderImageStore | None" = None

    def __init__(self, target_dir: "Path", ignored_prefix: "str | None" = None) -> "None":
        """Store the target directory and optional S3 prefix to strip."""
        self._target_dir = target_dir
        self._ignored_prefix = ignored_prefix

    @classmethod
    def for_folders(cls, store: "FolderImageStore", ignored_prefix: "str | None" = None) -> "Self":
        """Build a downloader that fills every shared cache folder of *store*.

        There is no single target directory in this mode, so none is set:
        every path comes from the store, which never creates a folder root.
        """
        downloader = cls.__new__(cls)
        downloader._ignored_prefix = ignored_prefix  # noqa: SLF001 - this factory owns the new instance
        downloader._store = store  # noqa: SLF001 - this factory owns the new instance
        return downloader

    def download(
        self,
        annotations: "ProjectAnnotations",
        project_cloud_storage: "CloudStorageInfo | None" = None,
    ) -> "DownloadStats":
        """Download images referenced in *annotations*.

        Returns counters of downloaded / cached / copied / failed images.
        When *project_cloud_storage* is provided, all images are downloaded
        from that storage by name; task source_storage is not used. When
        *project_cloud_storage* is None, all pending images are counted
        as failed.
        """
        prefix = project_cloud_storage.prefix.rstrip("/") if project_cloud_storage else ""
        image_tasks: dict[str, str] = {}
        for annotation in annotations.annotations:
            image_tasks.setdefault(_lookup_name(annotation, prefix), annotation.frame_path or annotation.image_name)
        if not image_tasks:
            return DownloadStats(total=0)

        stats = DownloadStats(total=len(image_tasks))
        first: dict[str, Path] = {}
        if self._store is None:
            pending = self._filter_cached(image_tasks, stats, project_cloud_storage)
            if not pending:
                logger.info(f"Все {stats.cached} изображений уже загружены в {self._target_dir}")
                return stats
            ensure_shared_dir(self._target_dir)
        else:
            pending, first = self._filter_held(self._store, image_tasks, stats, project_cloud_storage)
            if not pending and stats.failed:
                # No folder could take these images, so S3 was not asked for them.
                logger.info(f"Загрузка изображений: {stats.summary()}")
                return stats
            if not pending:
                logger.info(f"Все {stats.cached + stats.copied} изображений уже есть в общих каталогах кэша")
                return stats

        resolved = self._download_all(pending, stats, project_cloud_storage, first)
        for record in (*annotations.annotations, *annotations.deleted_images):
            key = resolved.get(_lookup_name(record, prefix))
            if key is not None:
                record.s3_image_path = key

        logger.info(f"Загрузка изображений: {stats.summary()}")
        return stats

    def _dest_path(
        self,
        frame_ref: "str",
        project_cloud_storage: "CloudStorageInfo | None",
    ) -> "Path":
        """Local destination mirroring the S3 layout below the storage prefix.

        With ``ignored_prefix`` set, only that leading key part is
        stripped instead of the full storage prefix (keeping more of the
        S3 hierarchy locally).
        """
        local_name = self._local_name(frame_ref, project_cloud_storage)
        return _confined_destination(self._target_dir, local_name, original=frame_ref)

    def _local_name(
        self,
        frame_ref: "str",
        project_cloud_storage: "CloudStorageInfo | None",
    ) -> "str":
        """Name of the image below the local root, mirroring the S3 key; see :meth:`_dest_path`."""
        prefix = project_cloud_storage.prefix if project_cloud_storage else ""
        full_key = _canonical_frame_key(prefix, frame_ref)
        local_root = self._ignored_prefix or prefix
        return _local_name_from_key(full_key, local_root, original=frame_ref)

    def _filter_cached(
        self,
        image_tasks: "dict[str, str]",
        stats: "DownloadStats",
        project_cloud_storage: "CloudStorageInfo | None",
    ) -> "dict[str, str]":
        """Remove already-cached images, updating *stats*. Return pending.

        The existence checks run concurrently: on a shared network cache
        each one is a round-trip, and there is one per image in the fetch.
        """
        entries = list(image_tasks.items())
        cached_flags = run_concurrent(
            entries,
            lambda entry: self._dest_path(entry[1], project_cloud_storage).is_file(),
            max_workers=Workers.s3,
            catch=(),
            desc="Checking local cache",
            unit="img",
        )
        pending: dict[str, str] = {}
        for (image_name, frame_ref), is_cached in zip(entries, cached_flags, strict=True):
            if is_cached is True:
                stats.cached += 1
            else:
                pending[image_name] = frame_ref
        return pending

    def _filter_held(
        self,
        store: "FolderImageStore",
        image_tasks: "dict[str, str]",
        stats: "DownloadStats",
        project_cloud_storage: "CloudStorageInfo | None",
    ) -> "tuple[dict[str, str], dict[str, Path]]":
        """Settle the images the shared cache folders hold, updating *stats*.

        Return the images left for S3 and, by image name, where each of
        them is first written.
        """
        entries = list(image_tasks.items())
        local_names = [self._local_name(frame_ref, project_cloud_storage) for _, frame_ref in entries]
        pending: dict[str, str] = {}
        first: dict[str, Path] = {}
        for (image_name, frame_ref), check in zip(
            entries, _check_all_folders(store, local_names, _PROJECT_STORAGE_PROGRESS.unit), strict=True
        ):
            _count_check(stats, check.outcome)
            if check.path is not None:
                pending[image_name] = frame_ref
                first[image_name] = check.path
        return pending, first

    def _download_all(
        self,
        pending: "dict[str, str]",
        stats: "DownloadStats",
        project_cloud_storage: "CloudStorageInfo | None" = None,
        first: "dict[str, Path] | None" = None,
    ) -> "dict[str, str]":
        """Download all pending images from project cloud storage by name lookup.

        *first* is filled when the images go to the shared cache folders: the
        first destination of every pending image, by image name.
        """
        if project_cloud_storage is None:
            stats.failed += len(pending)
            if pending:
                logger.warning(
                    "Project cloud storage не задан — все изображения помечены "
                    "как failed. Укажите project_id при вызове download_images."
                )
            return {}
        with s3_operation("загрузка изображений из S3", project_cloud_storage.bucket, project_cloud_storage.prefix):
            return self._download_from(pending, stats, project_cloud_storage, first or {})

    def _download_from(
        self,
        pending: "dict[str, str]",
        stats: "DownloadStats",
        project_cloud_storage: "CloudStorageInfo",
        first: "dict[str, Path]",
    ) -> "dict[str, str]":
        """Download *pending* from the project storage; see :meth:`_download_all`."""
        s3_client = make_s3_client(project_cloud_storage.endpoint_url or None)
        store = self._store
        save = _folder_save(store) if store is not None else None
        ready = _folder_ready(store) if store is not None else None
        resolved: dict[str, str] = {}
        if len(pending) <= _DIRECT_KEY_PROBE_LIMIT:
            direct = [
                Transfer(
                    name=name,
                    key=_canonical_frame_key(project_cloud_storage.prefix, frame),
                    path=first[name] if store is not None else self._dest_path(frame, project_cloud_storage),
                    local_name=self._local_name(frame, project_cloud_storage) if store is not None else "",
                )
                for name, frame in pending.items()
            ]
            absent = _download_image_batch(s3_client, project_cloud_storage.bucket, direct, stats, save, ready)
            resolved = {t.name: t.key for t in direct if t.name not in absent}
            pending = {name: pending[name] for name in absent}
            if not pending:
                return resolved
        name_to_key = self._resolve_s3_keys(s3_client, project_cloud_storage, pending)
        to_download: list[Transfer] = []
        missing: list[str] = []
        listed: dict[str, str] = {}
        for image_name in pending:
            s3_key = name_to_key.get(image_name)
            if s3_key is None:
                missing.append(image_name)
                continue
            if store is not None:
                # The listing may have moved the image to another local name: ask the folders again.
                listed[image_name] = s3_key
                continue
            dest = self._dest_path(f"/{s3_key}", project_cloud_storage)
            if dest.is_file():
                stats.cached += 1
                continue
            to_download.append(Transfer(name=image_name, key=s3_key, path=dest))
        if missing:
            stats.failed += len(missing)
            logger.warning(
                f"Не найдены на S3 ({len(missing)} шт.): "
                f"{', '.join(missing[:_MISSING_PREVIEW_LIMIT])}"
                f"{'...' if len(missing) > _MISSING_PREVIEW_LIMIT else ''}"
            )
        if store is not None:
            to_download = self._listed_transfers(store, listed, stats, project_cloud_storage)
        vanished = _download_image_batch(s3_client, project_cloud_storage.bucket, to_download, stats, save, ready)
        if vanished:
            stats.failed += len(vanished)
            logger.warning(f"Объекты исчезли с S3 после listing: {', '.join(vanished[:_MISSING_PREVIEW_LIMIT])}")
        return resolved | name_to_key

    def _listed_transfers(
        self,
        store: "FolderImageStore",
        listed: "dict[str, str]",
        stats: "DownloadStats",
        project_cloud_storage: "CloudStorageInfo",
    ) -> "list[Transfer]":
        """Settle the listed keys the shared cache folders hold; return the transfers left for S3."""
        local_names = [self._local_name(f"/{s3_key}", project_cloud_storage) for s3_key in listed.values()]
        transfers: list[Transfer] = []
        for (image_name, s3_key), local_name, check in zip(
            listed.items(),
            local_names,
            _check_all_folders(store, local_names, _PROJECT_STORAGE_PROGRESS.unit),
            strict=True,
        ):
            _count_check(stats, check.outcome)
            if check.path is not None:
                transfers.append(Transfer(name=image_name, key=s3_key, path=check.path, local_name=local_name))
        return transfers

    def _resolve_s3_keys(
        self,
        s3_client: "S3Client",
        project_cloud_storage: "CloudStorageInfo",
        pending: "dict[str, str]",
    ) -> "dict[str, str]":
        """Resolve pending images by listing, retaining full-key precedence."""
        resolved: dict[str, str] = {}
        name_to_key = self._build_project_storage_name_map(
            s3_client,
            project_cloud_storage.bucket,
            project_cloud_storage.prefix,
        )
        prefix = project_cloud_storage.prefix.rstrip("/")
        for image_name, frame_ref in pending.items():
            canonical = _canonical_frame_key(project_cloud_storage.prefix, frame_ref)
            relative = strip_key_prefix(canonical, project_cloud_storage.prefix)
            s3_key = name_to_key.get(relative)
            if s3_key is None and _resembles_sibling_key(frame_ref, prefix):
                logger.warning(
                    f"Кадр CVAT {frame_ref!r} похож на путь за пределами префикса {prefix!r}. "
                    "Проверьте облачное хранилище задачи и выберите кадр внутри префикса проекта."
                )
                continue
            s3_key = s3_key or name_to_key.get(canonical) or name_to_key.get(image_name)
            if s3_key is not None:
                resolved[image_name] = s3_key
        return resolved

    @staticmethod
    def _build_project_storage_name_map(
        s3_client: "S3Client",
        bucket: "str",
        prefix: "str",
    ) -> "dict[str, str]":
        """List objects under prefix; return name -> S3 key (full name + basename).

        The basename entries are what makes the ``image_name`` fallback in
        :meth:`_download_all` work: ``image_name`` is always a bare
        filename (the model validator collapses nested CVAT frame names
        into ``frame_path``).
        """
        pairs = list_s3_objects(s3_client, bucket, prefix)
        return names_with_basename_fallback((name, key) for key, name in pairs)


class _ImageTransferError(Exception):
    """A response body or local write failed after the request succeeded."""


def _retry_image_read(error: BaseException) -> bool:
    """Preserve S3 retries while retaining the phase of a body failure."""
    if isinstance(error, _ImageTransferError):
        return error.__cause__ is not None and _should_retry_s3(error.__cause__)
    return _should_retry_s3(error)


@network_retry(_retry_image_read, label="S3")
def _image_bytes(s3_client: "S3Client", bucket: str, key: str) -> bytes:
    """Read one object per active worker; request failures keep their identity."""
    response = s3_client.get_object(Bucket=bucket, Key=key)
    try:
        # The opaque boto3 response owns its streaming-body type. Reading happens
        # inside the retry boundary; no batch of response bodies is retained.
        data: bytes = response["Body"].read()
    except S3_TRANSFER_ERRORS as error:
        raise _ImageTransferError(f"Чтение тела S3 {key}: {error}") from error
    return data


_NOT_SAVED = "ни один общий каталог кэша не сохранил файл"


def _can_be_kept(store: "FolderImageStore", local_name: str) -> bool:
    """Tell whether a request to S3 for *local_name* can still end with the file in a folder.

    False once no enabled folder can be written and none holds the file: a
    folder root that vanished after the start of the command then costs one
    request, not one per file. While a folder is writable only the state of
    the run is read, so nothing is looked up on disk for every file.
    """
    return bool(store.folders.writable()) or bool(store.holders(local_name))


def _keep_in_folders(store: "FolderImageStore", local_name: str, data: bytes) -> bool:
    """Write *data* into every folder still lacking *local_name*; tell whether the file is kept.

    The lacking folders are looked up again at save time. When no folder
    took the bytes, the file is kept all the same if another writer saved it
    first: no enabled writable folder lacks it any more and an enabled
    folder holds it. Both are read after the write, so a folder that the
    failed write switched off counts in neither.
    """
    if store.write(local_name, data, store.lacking(local_name)):
        return True
    return not store.lacking(local_name) and bool(store.holders(local_name))


def _folder_save(store: "FolderImageStore") -> "Callable[[Transfer, bytes], None]":
    """Build the save step that writes a downloaded image into every folder still lacking it."""

    def save(transfer: Transfer, data: bytes) -> None:
        if not _keep_in_folders(store, transfer.local_name, data):
            raise _ImageTransferError(_NOT_SAVED)

    return save


def _folder_ready(store: "FolderImageStore") -> "Callable[[Transfer], bool]":
    """Build the check made before each request: false when no folder can keep the image any more."""
    return lambda transfer: _can_be_kept(store, transfer.local_name)


def _folder_sync_save(store: "FolderImageStore", s3_client: "S3Client", bucket: str) -> "Callable[[Transfer], None]":
    """Build the transfer of one synced object into every folder still lacking it.

    The object fails without a request once no folder can keep it, and after
    the download when it is kept nowhere.
    """

    def save(transfer: Transfer) -> None:
        if not _can_be_kept(store, transfer.local_name):
            raise OSError(_NOT_SAVED)
        data = s3_get_bytes(s3_client, bucket, transfer.key)
        if not _keep_in_folders(store, transfer.local_name, data):
            raise OSError(_NOT_SAVED)

    return save


def _download_image(
    s3_client: "S3Client",
    bucket: str,
    transfer: Transfer,
    save: "Callable[[Transfer, bytes], None] | None" = None,
    ready: "Callable[[Transfer], bool] | None" = None,
) -> bool:
    """Return False only for a missing key; abort on other request failures.

    *save* stores the bytes in place of the write into ``transfer.path``.
    *ready* is asked before the request; when it answers false the image
    fails without one.
    """
    if ready is not None and not ready(transfer):
        raise _ImageTransferError(_NOT_SAVED)
    try:
        data = _image_bytes(s3_client, bucket, transfer.key)
    except ClientError as error:
        if str(error.response.get("Error", {}).get("Code")) in _NOT_FOUND_CODES:
            return False
        raise
    except KeyError as error:
        # Malformed response fixtures/SDK payloads are counted as transfer
        # failures, as before; they never trigger a missing-key lookup.
        raise _ImageTransferError(f"Некорректный ответ S3 {transfer.key}") from error
    try:
        if save is None:
            replace_shared_bytes(transfer.path, data)
        else:
            save(transfer, data)
    except OSError as error:
        raise _ImageTransferError(f"Запись {transfer.path}: {error}") from error
    return True


def _download_image_batch(  # noqa: PLR0913, PLR0917
    s3_client: "S3Client",
    bucket: str,
    transfers: list[Transfer],
    stats: DownloadStats,
    save: "Callable[[Transfer, bytes], None] | None" = None,
    ready: "Callable[[Transfer], bool] | None" = None,
) -> list[str]:
    """Count successes/body/write failures and return missing names in order."""
    outcomes = run_concurrent(
        transfers,
        lambda transfer: _download_image(s3_client, bucket, transfer, save, ready),
        max_workers=Workers.s3,
        catch=(_ImageTransferError,),
        desc=_PROJECT_STORAGE_PROGRESS.desc,
        unit=_PROJECT_STORAGE_PROGRESS.unit,
    )
    missing: list[str] = []
    for transfer, outcome in zip(transfers, outcomes, strict=True):
        if isinstance(outcome, _ImageTransferError):
            stats.failed += 1
            logger.error(f"Не удалось загрузить {transfer.name} (key={transfer.key}): {outcome}")
        elif outcome is False:
            missing.append(transfer.name)
        else:
            stats.downloaded += 1
    return missing


def _download_one_s3(
    s3_client: "S3Client",
    bucket: "str",
    key: "str",
    dest: "Path",
) -> "None":
    """Download a single S3 object to *dest*; a failed write leaves nothing behind.

    The cache treats every existing file as complete, so the bytes go
    through a per-writer temp name and reach *dest* only by an atomic
    rename — a disk that fills up mid-write cannot leave a truncated
    image that later runs would skip as cached.
    """
    replace_shared_bytes(dest, s3_get_bytes(s3_client, bucket, key))


class S3Syncer:
    """Sync all objects under an S3 cloud storage prefix to a local directory.

    Unlike :class:`ImageDownloader` which downloads only images referenced
    in annotations, this class lists **all** objects in the S3 prefix and
    downloads any that are missing locally.  It never deletes local files
    and never uploads to S3.  With *ignored_prefix* set, local names are
    the S3 keys below that prefix instead of below the storage prefix.

    :meth:`for_folders` builds a syncer that keeps the same layout in the
    shared cache folders of a store instead of in one directory.
    """

    _store: "FolderImageStore | None" = None

    def __init__(self, target_dir: "Path", ignored_prefix: "str | None" = None) -> "None":
        """Store the target directory and optional S3 prefix to strip."""
        self._target_dir = target_dir
        self._ignored_prefix = ignored_prefix

    @classmethod
    def for_folders(cls, store: "FolderImageStore", ignored_prefix: "str | None" = None) -> "Self":
        """Build a syncer that fills every shared cache folder of *store*.

        There is no single target directory in this mode, so none is set:
        every path comes from the store, which never creates a folder root.
        """
        syncer = cls.__new__(cls)
        syncer._ignored_prefix = ignored_prefix  # noqa: SLF001 - this factory owns the new instance
        syncer._store = store  # noqa: SLF001 - this factory owns the new instance
        return syncer

    def sync(
        self, cs_info: "CloudStorageInfo", *, on_listed: "Callable[[Iterable[str]], None] | None" = None
    ) -> "DownloadStats":
        """List all objects under *cs_info* prefix and download missing ones.

        Returns counters of downloaded / cached / copied / failed files.
        The optional observer receives the exact keys before any destination checks or transfers.
        """
        with s3_operation("синхронизация", cs_info.bucket, cs_info.prefix):
            return self._sync(cs_info, on_listed)

    def _sync(
        self, cs_info: "CloudStorageInfo", on_listed: "Callable[[Iterable[str]], None] | None"
    ) -> "DownloadStats":
        """List and download the objects missing locally; see :meth:`sync`."""
        s3 = make_s3_client(cs_info.endpoint_url or None)
        objects = list_s3_objects(s3, cs_info.bucket, cs_info.prefix)
        if on_listed is not None:
            on_listed(key for key, _ in objects)
        if not objects:
            logger.info(f"Нет объектов в s3://{cs_info.bucket}/{cs_info.prefix}")
            return DownloadStats(total=0)

        if self._store is not None:
            return self._sync_to_folders(self._store, s3, cs_info, objects)

        stats = DownloadStats(total=len(objects))
        local_root = self._ignored_prefix or cs_info.prefix
        transfers: list[Transfer] = []
        destinations: dict[Path, str] = {}
        for key, name in objects:
            _validate_relative_key(key, original=key)
            local_name = _local_name_from_key(key, local_root, original=key)
            destination = _confined_destination(self._target_dir, local_name, original=key)
            resolved = destination.resolve()
            if resolved in destinations:
                raise Cveta2Error(
                    f"Объекты S3 {destinations[resolved]!r} и {key!r} имеют одно назначение {destination}"
                )
            destinations[resolved] = key
            transfers.append(Transfer(name=name, key=key, path=destination))
        # A file destination cannot also be a parent of another destination.
        for destination in destinations:
            if any(parent in destinations for parent in destination.parents):
                raise Cveta2Error(f"Конфликт назначений S3: {destination} вложен в другой файл")
        to_download = [t for t in transfers if not t.path.is_file()]
        stats.cached = stats.total - len(to_download)

        if not to_download:
            logger.info(f"Все {stats.cached} файлов уже загружены в {self._target_dir}")
            return stats

        ensure_shared_dir(self._target_dir)
        _download_pending(
            s3,
            cs_info.bucket,
            to_download,
            stats,
            _S3_SYNC_PROGRESS,
        )

        logger.info(f"S3 sync: {stats.summary()}")
        return stats

    def _sync_to_folders(
        self,
        store: "FolderImageStore",
        s3: "S3Client",
        cs_info: "CloudStorageInfo",
        objects: "list[tuple[str, str]]",
    ) -> "DownloadStats":
        """Bring every listed object into every shared cache folder; see :meth:`sync`.

        Destinations are compared by their name below the project directory,
        not by a path on disk: a folder may be missing on this machine. Every
        name is checked before the first copy or download.
        """
        stats = DownloadStats(total=len(objects))
        local_root = self._ignored_prefix or cs_info.prefix
        owners: dict[PurePosixPath, str] = {}
        for key, _ in objects:
            _validate_relative_key(key, original=key)
            local_name = PurePosixPath(_local_name_from_key(key, local_root, original=key))
            if local_name in owners:
                raise Cveta2Error(f"Объекты S3 {owners[local_name]!r} и {key!r} имеют одно назначение {local_name}")
            owners[local_name] = key
        # A file destination cannot also be a parent of another destination.
        for local_name in owners:
            if any(parent in owners for parent in local_name.parents):
                raise Cveta2Error(f"Конфликт назначений S3: {local_name} вложен в другой файл")

        # No two objects share a name, so the names line up with the listing.
        checks = _check_all_folders(store, [name.as_posix() for name in owners], _S3_SYNC_PROGRESS.unit)
        to_download: list[Transfer] = []
        for (key, name), local_name, check in zip(objects, owners, checks, strict=True):
            _count_check(stats, check.outcome)
            if check.path is not None:
                to_download.append(Transfer(name=name, key=key, path=check.path, local_name=local_name.as_posix()))
        if not to_download and not stats.failed:
            logger.info(f"Все {stats.cached + stats.copied} файлов уже есть в общих каталогах кэша")
            return stats

        save = _folder_sync_save(store, s3, cs_info.bucket)
        _download_pending(s3, cs_info.bucket, to_download, stats, _S3_SYNC_PROGRESS, transfer=save)
        logger.info(f"S3 sync: {stats.summary()}")
        return stats
