"""Annotation cache kept in every shared cache folder (plus the optional S3 mirror).

Each folder holds the entries of this cveta2 version under
``task_annotations/v<schema version>/project_<id>/task_<id>/``. A read takes
the first valid copy in folder order and fills the folders that lacked it; a
write goes to every writable folder, then to S3. A shared folder belongs to
the whole team, so a read never deletes an entry, and the entries of other
schema versions are left to the cveta2 versions that wrote them.

The folders are group-writable, so another member can plant a symlink in
them: an entry is reached only through ``check_real_levels`` and read without
following a link, and a linked entry is skipped, never parsed or replaced.
Invalidation finds a task's directories by listing real directories level by
level, so a linked level is never followed or removed.
"""

import errno
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from loguru import logger

from cveta2.adapters.files.cache_folders import (
    check_real_levels,
    is_folder_error,
    read_file_nofollow,
    write_file_atomic,
)
from cveta2.adapters.s3.task_cache import (
    _META,
    AnnotationCacheFactory,
    CachedAnnotationsEntry,
    CachedTaskMetaEntry,
    S3CacheBackend,
    _cached_jobs,
    _parse_entry,
)
from cveta2.application.ports.cache import AnnotationScope, TaskCache, TaskMeta
from cveta2.application.ports.cache_folders import CacheFolders
from cveta2.application.ports.dtos import RawAnnotations, RawJob
from cveta2.application.settings import CacheProjectSettings
from cveta2.domain.cache import _SOURCE_S3, CACHE_SCHEMA_VERSION, CachedEntryHeader, CachedJob
from cveta2.domain.cache_folders import TASKS_SUBDIR, project_tasks_relpath
from cveta2.domain.models import TaskInfo
from cveta2.domain.storage import CloudStorageInfo

# Why a folder gave no bytes for an entry: there is no file, or it cannot be read.
_Absent = Literal["missing", "unreadable"]
# What the scan of a read learned about a folder: it served the entry, or why it did not.
_Seen = Literal["hit", "missing", "unreadable", "invalid"]
# How often strict invalidation removes one task directory while another user's run changes it.
_REMOVAL_ATTEMPTS: Final = 3


def _real_dirs(directory: Path, wanted: Callable[[str], bool]) -> list[Path]:
    """Return the real subdirectories of *directory* with a wanted name; a symlink is never one."""
    try:
        with os.scandir(directory) as listing:
            return sorted(
                Path(item.path) for item in listing if wanted(item.name) and item.is_dir(follow_symlinks=False)
            )
    except FileNotFoundError:
        return []


class FolderTaskCache:
    """Cache of raw annotations per job in every shared cache folder, plus optional S3.

    The fetch decides which jobs are cacheable; this class only stores and
    validates entries. An ``OSError`` below a folder is reported to the
    folder set and never raised from a read or a write.
    """

    def __init__(self, folders: CacheFolders, project_id: int, s3: S3CacheBackend | None = None) -> None:
        """Store the folder set of the command, the project and the optional S3 backend."""
        self._folders = folders
        self._relative = project_tasks_relpath(project_id).parts
        self._project_dir = f"project_{project_id}"
        self._s3 = s3
        self._legacy_dropped: set[int] = set()

    def get(self, task: TaskInfo, scope: AnnotationScope) -> RawAnnotations | None:
        """Return the cached shapes of *scope*, or None on miss."""
        entry = self._read(task, scope.name, CachedAnnotationsEntry, _cached_jobs(scope.jobs))
        return None if entry is None else RawAnnotations(shapes=entry.shapes)

    def put(self, task: TaskInfo, scope: AnnotationScope, annotations: RawAnnotations) -> None:
        """Cache *scope*'s shapes; the first write of a task also drops its old S3 object."""
        entry = CachedAnnotationsEntry(
            schema_version=CACHE_SCHEMA_VERSION,
            task_id=task.id,
            task_updated_date=task.updated_date,
            jobs=_cached_jobs(scope.jobs),
            cached_at=datetime.now(UTC).isoformat(),
            shapes=list(annotations.shapes),
        )
        self._write(task.id, scope.name, entry)

    def get_meta(self, task: TaskInfo, jobs: Sequence[RawJob]) -> TaskMeta | None:
        """Return the task's cached frame metadata and issues while task and all jobs are unchanged."""
        entry = self._read(task, _META, CachedTaskMetaEntry, _cached_jobs(jobs))
        return None if entry is None else TaskMeta(data_meta=entry.data_meta, issues=entry.issues)

    def put_meta(self, task: TaskInfo, jobs: Sequence[RawJob], meta: TaskMeta) -> None:
        """Cache the task's frame metadata and complete issues against all of its jobs."""
        entry = CachedTaskMetaEntry(
            schema_version=CACHE_SCHEMA_VERSION,
            task_id=task.id,
            task_updated_date=task.updated_date,
            jobs=_cached_jobs(jobs),
            cached_at=datetime.now(UTC).isoformat(),
            data_meta=meta.data_meta,
            issues=list(meta.issues),
        )
        self._write(task.id, _META, entry)

    def keep_only(self, task_id: int, scopes: Sequence[AnnotationScope]) -> None:
        """Delete the task's entries other than *scopes* from this version's subtree of every writable folder."""
        # The task's metadata entry is checked against all jobs when read, never pruned here.
        wanted = {f"{scope.name}.json" for scope in scopes} | {f"{_META}.json"}
        for root in self._folders.writable():
            task_dir = self._task_dir(root, task_id)
            try:
                check_real_levels(root, task_dir)
                with os.scandir(task_dir) as listing:
                    stale = [
                        Path(item.path)
                        for item in listing
                        if item.name.endswith(".json")
                        and item.name not in wanted
                        and not item.is_symlink()
                        and item.is_file(follow_symlinks=False)
                    ]
                for path in stale:
                    path.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
            except OSError as error:
                self._folders.record_error(root, error, task_dir)

    def invalidate(self, task_id: int, *, strict: bool = False) -> None:
        """Remove every entry of *task_id* from every schema version of every writable folder, then from S3.

        Only a task mutation calls this. Without ``strict`` nothing is
        raised: a folder that cannot be cleared is reported to the folder
        set. With ``strict=True`` (before the mutation) every folder is
        tried again first, a folder that is unavailable or fails as a whole
        only gets the stale-entries warning, and the call raises when a task
        directory that can be reached still holds entries, when the task
        directories of a folder cannot be listed, or S3 fails.
        """
        if strict:
            self._folders.recheck()
        for root in self._folders.writable():
            self._clear(root, task_id, strict=strict)
        if self._s3 is not None:
            self._s3.delete_task(task_id, strict=strict)
            self._legacy_dropped.add(task_id)

    def prune(self, live_task_ids: set[int]) -> int:
        """Leave every shared folder as it is: another user's run may still need the entries."""
        del live_task_ids
        return 0

    def remove_legacy_entries(self) -> int:
        """Leave every shared folder as it is: the old per-task format never lived in one."""
        return 0

    def _task_dir(self, root: Path, task_id: int) -> Path:
        """Return the task's entry directory in *root*, joined lexically."""
        return root.joinpath(*self._relative, f"task_{task_id}")

    def _task_dirs(self, root: Path, task_id: int) -> list[Path]:
        """Return the task's entry directory under every schema version of *root*.

        Each level is listed and only real directories are entered: a
        symlinked level is skipped, never followed (``glob`` would follow it).
        """
        tasks_root = root / TASKS_SUBDIR
        check_real_levels(root, tasks_root)
        return [
            task_dir
            for version in _real_dirs(tasks_root, lambda name: name.startswith("v"))
            for project in _real_dirs(version, lambda name: name == self._project_dir)
            for task_dir in _real_dirs(project, lambda name: name == f"task_{task_id}")
        ]

    def _clear(self, root: Path, task_id: int, *, strict: bool) -> None:
        """Remove the task's directories from *root*; strict removal raises when entries remain.

        A level that cannot be listed may hide entries a later fetch would
        trust, so strict removal raises for it too. Only a failure of the
        whole folder, or a level that is a link or not a directory (which no
        reader passes either), is reported and left behind.
        """
        try:
            task_dirs = self._task_dirs(root, task_id)
        except OSError as error:
            if strict and not (is_folder_error(root, error) or isinstance(error, NotADirectoryError)):
                raise
            self._folders.record_error(root, error, root / TASKS_SUBDIR, stale=strict)
            return
        if not task_dirs:
            # Nothing found may mean the root went away after the folders were checked (a disk unmounted).
            gone = FileNotFoundError(errno.ENOENT, "shared cache folder root is gone")
            if is_folder_error(root, gone):
                self._folders.record_error(root, gone, root, stale=True)
            return
        for task_dir in task_dirs:
            if strict:
                if not self._remove_strictly(root, task_id, task_dir):
                    return
                continue
            try:
                shutil.rmtree(task_dir)
            except FileNotFoundError:
                continue
            except OSError as error:
                self._folders.record_error(root, error, task_dir)

    def _remove_strictly(self, root: Path, task_id: int, task_dir: Path) -> bool:
        """Remove one task directory before the task changes; return False when *root* failed as a whole.

        A removal that races with another user's run is tried again. An
        error is raised only while the directory still holds entries.
        """
        for _ in range(_REMOVAL_ATTEMPTS):
            try:
                shutil.rmtree(task_dir)
            except OSError as error:
                failure = error
                if not isinstance(error, FileNotFoundError) and error.errno != errno.ENOTEMPTY:
                    break
            else:
                return True
        if is_folder_error(root, failure):
            self._folders.record_error(root, failure, task_dir, stale=True)
            return False
        if self._holds_entries(root, task_id, task_dir):
            raise failure
        return True

    def _holds_entries(self, root: Path, task_id: int, task_dir: Path) -> bool:
        """Tell whether *task_dir* is still a real directory with a ``*.json`` entry in it."""
        try:
            if task_dir not in self._task_dirs(root, task_id):
                return False
            with os.scandir(task_dir) as listing:
                return any(item.name.endswith(".json") for item in listing)
        except FileNotFoundError:
            return False
        except OSError:
            # The directory cannot be listed, so nothing proves its entries are gone.
            return True

    def _load(self, root: Path, task: TaskInfo, label: str) -> bytes | _Absent:
        """Return the entry's bytes from *root* without following a link below the root."""
        path = self._task_dir(root, task.id) / f"{label}.json"
        try:
            check_real_levels(root, path)
            return read_file_nofollow(path)
        except FileNotFoundError:
            return "missing"
        except OSError as error:
            logger.warning(
                f"Общий каталог кэша {root}: запись кэша аннотаций задачи {task.id} не читается "
                f"({type(error).__name__}) — пропущена."
            )
            return "unreadable"

    def _store(self, root: Path, task_id: int, label: str, data: bytes) -> None:
        """Write the entry into *root*; a failure is reported to the folder set."""
        path = self._task_dir(root, task_id) / f"{label}.json"
        try:
            write_file_atomic(root, path, data)
        except OSError as error:
            self._folders.record_error(root, error, path.parent)

    def _write(self, task_id: int, label: str, entry: CachedEntryHeader) -> None:
        data = entry.model_dump_json().encode()
        for root in self._folders.writable():
            self._store(root, task_id, label, data)
        if self._s3 is not None:
            self._s3.put(f"task_{task_id}/{label}.json", data)
            if task_id not in self._legacy_dropped:
                self._legacy_dropped.add(task_id)
                self._s3.delete_legacy(task_id)

    def _read[Entry: CachedEntryHeader](
        self, task: TaskInfo, label: str, model: type[Entry], jobs: list[CachedJob]
    ) -> Entry | None:
        """Return the first valid entry in folder order, else the S3 one, and fill the folders lacking it.

        A folder hit never touches S3 and an S3 hit is not written back to
        S3. No entry is deleted here, however invalid.
        """

        def parse(raw: bytes, root: Path) -> Entry | None:
            return _parse_entry(raw, model, task, jobs, label=label, source=f"Общий каталог кэша {root}")

        seen: dict[Path, _Seen] = {}
        found: Entry | None = None
        data = b""
        for root in self._folders.readable():
            raw = self._load(root, task, label)
            if isinstance(raw, str):
                seen[root] = raw
                continue
            found = parse(raw, root)
            if found is not None:
                seen[root] = "hit"
                data = raw
                break
            seen[root] = "invalid"
        if found is None and self._s3 is not None:
            shared = self._s3.get(f"task_{task.id}/{label}.json")
            if shared is not None:
                found = _parse_entry(shared, model, task, jobs, label=label, source=_SOURCE_S3)
                data = shared
        if found is not None:
            self._back_fill(task, label, data, seen, lambda raw, root: parse(raw, root) is not None)
        return found

    def _back_fill(
        self, task: TaskInfo, label: str, data: bytes, seen: Mapping[Path, _Seen], valid: Callable[[bytes, Path], bool]
    ) -> None:
        """Write the hit's bytes into every writable folder whose entry is missing or invalid.

        A folder the scan did not reach is read here: a valid entry that
        differs from the hit is kept. An unreadable entry is left alone.
        """
        for root in self._folders.writable():
            state = seen.get(root)
            if state in {"hit", "unreadable"}:
                continue
            if state is None:
                current = self._load(root, task, label)
                if current in {"unreadable", data} or (isinstance(current, bytes) and valid(current, root)):
                    continue
            self._store(root, task.id, label, data)


class FolderCacheFactory:
    """Construct the task cache of a command: in its shared cache folders when it has them."""

    def create(
        self,
        project_id: int,
        cs_info: CloudStorageInfo | None,
        settings: CacheProjectSettings,
        *,
        local_only: bool = False,
        folders: CacheFolders | None = None,
    ) -> TaskCache:
        """Build a project cache, optionally without its S3 mirror.

        With *folders* the entries live in every shared cache folder and the
        personal ``tasks_root`` setting is ignored; without them this is the
        personal single-directory cache.
        """
        if folders is None:
            return AnnotationCacheFactory().create(project_id, cs_info, settings, local_only=local_only)
        return FolderTaskCache(
            folders,
            project_id,
            s3=None if local_only else S3CacheBackend.from_cloud_storage(cs_info, task_cache_s3=settings.task_cache_s3),
        )
