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
"""

import os
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from loguru import logger

from cveta2.adapters.files.cache_folders import check_real_levels, read_file_nofollow, write_file_atomic
from cveta2.adapters.s3.task_cache import (
    _META,
    CachedAnnotationsEntry,
    CachedTaskMetaEntry,
    S3CacheBackend,
    _cached_jobs,
    _parse_entry,
)
from cveta2.application.ports.cache import AnnotationScope, TaskMeta
from cveta2.application.ports.cache_folders import CacheFolders
from cveta2.application.ports.dtos import RawAnnotations, RawJob
from cveta2.domain.cache import _SOURCE_S3, CACHE_SCHEMA_VERSION, CachedEntryHeader, CachedJob
from cveta2.domain.cache_folders import project_tasks_relpath
from cveta2.domain.models import TaskInfo

# Why a folder gave no bytes for an entry: there is no file, or it cannot be read.
_Absent = Literal["missing", "unreadable"]
# What the scan of a read learned about a folder: it served the entry, or why it did not.
_Seen = Literal["hit", "missing", "unreadable", "invalid"]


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
