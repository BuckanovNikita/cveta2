"""Annotation cache kept in every shared cache folder (plus the optional S3 mirror).

Each folder holds the entries of this cveta2 version under
``task_annotations/v<schema version>/project_<id>/task_<id>/``. A read takes
the first valid copy in folder order and fills the folders that lacked it; a
write goes to every writable folder, then to S3. A shared folder belongs to
the whole team, so a read never deletes an entry, and the entries of other
schema versions are left to the cveta2 versions that wrote them.

The folders are group-writable, so another member can plant a symlink in
them, also while a command runs. An entry is read with ``read_file_below``,
which opens every level and the file relative to the descriptor of the level
above without following a link: a linked entry is skipped, never parsed or
replaced. Listings and removals reach their directory the same way
(``open_directory_below``) and then list, unlink and remove relative to its
descriptor, keeping only real directories and files, so a level swapped for a
link after it was looked at is refused, never followed or removed. Where the
platform has no directory descriptors, a link that is there when the
directory is reached is refused and the rest works by path.
"""

import errno
import os
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from loguru import logger

from cveta2.adapters.files.cache_folders import (
    is_folder_error,
    open_directory_below,
    read_file_below,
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


def _is_refused_level(error: OSError) -> bool:
    """Tell whether *error* says a level is a link or not a directory, which no reader passes either."""
    return isinstance(error, NotADirectoryError) or error.errno == errno.ELOOP


@contextmanager
def _naming(directory: Path) -> Iterator[None]:
    """Make an ``OSError`` raised while working in *directory* name it, as a call by path would.

    A call beside a descriptor reports only the name it was given, such as
    ``v6``, and strict invalidation shows the error text to the user, who
    must learn which folder failed. The class and ``errno`` stay as they
    are: the callers decide by them.
    """
    try:
        yield
    except OSError as error:
        named = isinstance(error.filename, str) and Path(error.filename).is_absolute()
        if error.errno is not None and not named:
            error.filename = str(directory)
        raise


def _real_dirs(root: Path, directory: Path, wanted: Callable[[str], bool]) -> list[Path]:
    """Return the real subdirectories of *directory* below *root* with a wanted name; a symlink is never one.

    *directory* is reached without following a link below *root*; a
    directory that is not there has no subdirectories.
    """
    try:
        with (
            _naming(directory),
            open_directory_below(root, directory) as descriptor,
            os.scandir(directory if descriptor is None else descriptor) as listing,
        ):
            return sorted(
                directory / item.name for item in listing if wanted(item.name) and item.is_dir(follow_symlinks=False)
            )
    except FileNotFoundError:
        return []


def _remove_tree(root: Path, directory: Path) -> None:
    """Remove *directory* below *root* with everything in it, never through a link at a level above it."""
    with _naming(directory), open_directory_below(root, directory.parent) as parent:
        # ``rmtree`` removes relative to a descriptor only where it walks by descriptors itself.
        # One that does not say it does is given the path, the form every ``rmtree`` takes.
        if parent is None or not getattr(shutil.rmtree, "avoids_symlink_attacks", False):
            shutil.rmtree(directory)
        else:
            shutil.rmtree(directory.name, dir_fd=parent)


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
            # What is being done when an error comes: the listing is a read, the removals are writes.
            action: Literal["write", "read"] = "read"
            try:
                with open_directory_below(root, task_dir) as descriptor:
                    with os.scandir(task_dir if descriptor is None else descriptor) as listing:
                        stale = [
                            item.name
                            for item in listing
                            if item.name.endswith(".json")
                            and item.name not in wanted
                            and not item.is_symlink()
                            and item.is_file(follow_symlinks=False)
                        ]
                    action = "write"
                    for name in stale:
                        with suppress(FileNotFoundError):
                            if descriptor is None:
                                (task_dir / name).unlink()
                            else:
                                os.unlink(name, dir_fd=descriptor)
            except FileNotFoundError:
                continue
            except OSError as error:
                self._folders.record_error(root, error, task_dir, action=action)

    def invalidate(self, task_id: int, *, strict: bool = False) -> None:
        """Remove every entry of *task_id* from every schema version of every writable folder, then from S3.

        Only a task mutation calls this. Without ``strict`` nothing is
        raised: a folder that fails as a whole is reported to the folder
        set with the stale-entries hint, and a directory whose entries could
        not be listed or removed gets its own warning that says so, because
        a later fetch would trust what stayed there. With ``strict=True``
        (before the mutation) every folder is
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

    def _task_dirs(self, root: Path, task_id: int, skipped: list[OSError] | None = None) -> list[Path]:
        """Return the task's entry directory under every schema version of *root*.

        Each level is listed and only real directories are entered: a
        symlinked level is skipped, never followed (``glob`` would follow it).
        Every directory is found before the caller removes one. With
        *skipped* a schema version whose levels cannot be listed is left out
        and its error is appended there, so the other versions are still
        found; without it the error is raised.
        """
        found: list[Path] = []
        for version in _real_dirs(root, root / TASKS_SUBDIR, lambda name: name.startswith("v")):
            try:
                found += [
                    task_dir
                    for project in _real_dirs(root, version, lambda name: name == self._project_dir)
                    for task_dir in _real_dirs(root, project, lambda name: name == f"task_{task_id}")
                ]
            except OSError as error:
                if skipped is None:
                    raise
                skipped.append(error)
        return found

    def _warn_left(self, root: Path, task_id: int, directory: Path, error: OSError) -> None:
        """Say that the task's entries stayed in *directory* of a folder that is still in use.

        The folder goes on serving them, and a later fetch would trust them
        and copy them into the other folders, so the user is told what to
        repair and that the entries have to be written again afterwards.
        """
        logger.warning(
            f"Общий каталог кэша {root}: записи кэша аннотаций задачи {task_id} не удалены из {directory} "
            f"({type(error).__name__}); исправьте права в этом каталоге, затем выполните cveta2 fetch --force."
        )

    def _unlisted(self, root: Path, task_id: int, error: OSError) -> bool:
        """Report a level of the task's entries that could not be listed; tell whether *root* failed as a whole."""
        if is_folder_error(root, error):
            self._folders.record_error(root, error, root / TASKS_SUBDIR, stale=True, action="read")
            return True
        named = isinstance(error.filename, str) and Path(error.filename).is_absolute()
        self._warn_left(root, task_id, Path(error.filename) if named else root / TASKS_SUBDIR, error)
        return False

    def _clear(self, root: Path, task_id: int, *, strict: bool) -> None:
        """Remove the task's directories from *root*; strict removal raises when entries remain.

        A level that cannot be listed may hide entries a later fetch would
        trust, so strict removal raises for it too. Only a failure of the
        whole folder, or a level that is a link or not a directory (which no
        reader passes either), is reported and left behind. Removal after
        the change never raises: it clears every schema version it can
        list, and what it could not list or remove is reported as left.
        """
        task_dirs = self._found(root, task_id, strict=strict)
        for task_dir in task_dirs or ():
            if strict:
                if not self._remove_strictly(root, task_id, task_dir):
                    return
                continue
            try:
                _remove_tree(root, task_dir)
            except FileNotFoundError:
                continue
            except OSError as error:
                if is_folder_error(root, error):
                    self._folders.record_error(root, error, task_dir, stale=True)
                    return
                self._warn_left(root, task_id, task_dir, error)

    def _found(self, root: Path, task_id: int, *, strict: bool) -> list[Path] | None:
        """List the task's directories in *root* for removal; None when *root* failed as a whole.

        What could not be listed is reported here. Strict removal raises
        for it instead, unless the whole folder failed or the level is one
        no reader passes.
        """
        skipped: list[OSError] = []
        try:
            task_dirs = self._task_dirs(root, task_id, None if strict else skipped)
        except OSError as error:
            if strict and not (is_folder_error(root, error) or _is_refused_level(error)):
                raise
            self._unlisted(root, task_id, error)
            return None
        for unlisted in skipped:
            if self._unlisted(root, task_id, unlisted):
                # The whole folder is switched off: its warning carries the stale-entries hint.
                return None
        if not task_dirs and not skipped:
            # Nothing found may mean the root went away after the folders were checked (a disk unmounted).
            gone = FileNotFoundError(errno.ENOENT, "shared cache folder root is gone")
            if is_folder_error(root, gone):
                self._folders.record_error(root, gone, root, stale=True, action="read")
        return task_dirs

    def _remove_strictly(self, root: Path, task_id: int, task_dir: Path) -> bool:
        """Remove one task directory before the task changes; return False when *root* failed as a whole.

        A removal that races with another user's run is tried again. An
        error is raised only while the directory still holds entries. A
        level that became a link meanwhile hides them from every reader, so
        the command goes on, with the warning that they were not removed.
        """
        for _ in range(_REMOVAL_ATTEMPTS):
            try:
                _remove_tree(root, task_dir)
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
        if _is_refused_level(failure):
            self._warn_left(root, task_id, task_dir, failure)
        return True

    def _holds_entries(self, root: Path, task_id: int, task_dir: Path) -> bool:
        """Tell whether *task_dir* is still a real directory with a ``*.json`` entry in it."""
        try:
            if task_dir not in self._task_dirs(root, task_id):
                return False
            with (
                open_directory_below(root, task_dir) as descriptor,
                os.scandir(task_dir if descriptor is None else descriptor) as listing,
            ):
                return any(item.name.endswith(".json") for item in listing)
        except FileNotFoundError:
            return False
        except OSError as error:
            # A level that became a link is no real directory any more. Any other
            # directory that cannot be listed proves nothing about its entries.
            return not _is_refused_level(error)

    def _load(self, root: Path, task: TaskInfo, label: str) -> bytes | _Absent:
        """Return the entry's bytes from *root* without following a link below the root."""
        path = self._task_dir(root, task.id) / f"{label}.json"
        try:
            return read_file_below(root, path)
        except FileNotFoundError:
            return "missing"
        except OSError as error:
            if is_folder_error(root, error):
                # The folder as a whole fails (a dying disk): it is switched off, not tried again per entry.
                self._folders.record_error(root, error, path.parent, action="read")
            else:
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
