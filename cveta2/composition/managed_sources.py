"""Bind managed source inventory and selective reads to CVAT and S3."""

import threading
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.config.settings import CacheConfig, is_cache_disabled, resolve_images_cache_dirs
from cveta2.adapters.execution.concurrency import run_concurrent
from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.dataset import populate_record_paths
from cveta2.adapters.files.managed_images import cache_projects_for_paths
from cveta2.adapters.s3.folder_task_cache import FolderCacheFactory
from cveta2.adapters.s3.managed_csv import inspect_object, read_object
from cveta2.application.client.job_cache import CachedAnnotations
from cveta2.application.client.shared import FetchContext, TaskSkip
from cveta2.application.use_cases.promotion import PromotionDependencies, promote_completed_annotations
from cveta2.composition.client import CvatClient
from cveta2.composition.files import open_cache_folders
from cveta2.composition.workflows import load_ignore_sets, project_cloud_storage
from cveta2.domain.managed.metadata import CvatProjectSource, ManagedDatasetError, ManagedSource, S3CsvSource
from cveta2.domain.managed.snapshot import (
    ObservedJob,
    ObservedObject,
    ObservedProject,
    ObservedSource,
    ObservedTask,
    regular_job_statuses,
)
from cveta2.domain.models import CSV_COLUMNS, TaskInfo

if TYPE_CHECKING:
    from cveta2.application.ports.cache import TaskCache
    from cveta2.application.ports.cache_folders import CacheFolders
    from cveta2.domain.class_registry import ApiClass
    from cveta2.domain.storage import CloudStorageInfo


@dataclass
class _Project:
    context: FetchContext
    tasks: dict[int, TaskInfo]
    storage: "CloudStorageInfo | None"
    cache: CachedAnnotations | None
    roots: tuple[Path, ...]
    ignored_prefix: str | None


def _jobs(client: CvatClient, task_id: int) -> list[ObservedJob]:
    return [
        ObservedJob(
            job_id=job.id,
            type=job.type,
            start_frame=job.start_frame,
            stop_frame=job.stop_frame,
            stage=job.stage,
            state=job.state,
            updated_at=job.updated_date,
        )
        for job in sorted(client.api.get_task_jobs(task_id), key=lambda job: job.id)
    ]


def _task(client: CvatClient, task: TaskInfo, ignored: set[int]) -> ObservedTask:
    with phase(f"CVAT task {task.id}: jobs and data status"):
        jobs = _jobs(client, task.id)
        return ObservedTask(
            task_id=task.id,
            status=task.status,
            updated_at=task.updated_date,
            outcome="ignored" if task.id in ignored else "read" if client.get_task_size(task.id) else "no-data",
            jobs=jobs,
        )


class ManagedSources:
    """One set of live connections and per-project fetch contexts per update."""

    def __init__(self, stack: ExitStack) -> None:
        """Share client lifetime and project metadata throughout one fetch."""
        self.stack = stack
        self.client: CvatClient | None = None
        self.projects: dict[int, _Project] = {}
        self.roots: list[tuple[Path, ...]] = []
        self._folders: CacheFolders | None = None
        self._folders_opened = False

    def _client(self) -> CvatClient:
        """Return the run's CVAT client, opening it on first use."""
        if self.client is None:
            self.client = self.stack.enter_context(CvatClient())
        return self.client

    def _cache_folders(self) -> "CacheFolders | None":
        """Return the run's shared cache folders, opened on first need so that each folder is reported once."""
        if not self._folders_opened:
            self._folders = open_cache_folders()
            self._folders_opened = True
        return self._folders

    @staticmethod
    def fetch_registry(url: str) -> list["ApiClass"]:
        """Read the dataset's current class API response."""
        return HttpClassApi().fetch(url)

    def inspect(self, source: ManagedSource) -> ObservedSource:
        """List source state including ignored tasks, without reading annotation bodies."""
        if isinstance(source, S3CsvSource):
            with phase(f"S3 HEAD {source.uri}"):
                return inspect_object(source)
        with phase(f"CVAT project {source.project_id}: task and job inventory"):
            return self._project(self._client(), source)

    def promote_completed(self, sources: Sequence[CvatProjectSource]) -> None:
        """Promote completed annotation in each project, in the given order, before any of them is listed.

        Every project is resolved first, so a wrong project ID in a later
        source stops the run before the first CVAT change.
        """
        client = self._client()
        projects = []
        for source in sources:
            name = client.get_project(source.project_id).name
            ignored, _ = load_ignore_sets(name, project_id=source.project_id)
            projects.append((source.project_id, name, ignored or set()))
        for project_id, name, ignored in projects:
            with phase(f"Принятие готовой разметки проекта {project_id}"):
                promote_completed_annotations(
                    client,
                    project_id,
                    ignored,
                    deps=PromotionDependencies(
                        runner=run_concurrent,
                        # One task at a time, like the inventory, whatever an earlier call configured.
                        workers=1,
                        open_cache=partial(self._promotion_cache, client, project_id, name),
                        lock_factory=threading.Lock,
                        # The inventory that follows stops on the same failed job read.
                        stop_on_read_failure=True,
                    ),
                )

    def _promotion_cache(self, client: CvatClient, project_id: int, name: str) -> "TaskCache":
        """Open the cache whose entries promotion clears before a task's jobs change."""
        folders = self._cache_folders()
        if folders is not None:
            # No task changes while no shared cache folder can be read; this holds with the cache disabled too.
            folders.require(write=False)
        settings = CacheConfig.load().for_project(name, project_id)
        # A disabled cache still has entries from earlier runs in the folders, and no S3 mirror to ask CVAT for.
        disabled = is_cache_disabled()
        storage = None if disabled else client.detect_project_cloud_storage(project_id)
        return FolderCacheFactory().create(project_id, storage, settings, local_only=disabled, folders=folders)

    def _project(self, client: CvatClient, source: CvatProjectSource) -> ObservedProject:
        project_id = source.project_id
        name = client.get_project(project_id).name
        context = replace(client.prepare_fetch(project_id, project_name=name), raise_on_failure=True)
        ignored, _ = load_ignore_sets(name, project_id=project_id)
        ignored = ignored or set()
        tasks = {task.id: task for task in context.tasks}
        observed = []
        if tasks:
            with phase(f"Инвентаризация задач проекта {project_id}", len(tasks)) as advance:
                for number in sorted(tasks):
                    observed.append(_task(client, tasks[number], ignored))
                    advance()
        roots = tuple(resolve_images_cache_dirs(name, project_id=project_id, organization=client.organization or ""))
        storage = client.detect_project_cloud_storage(project_id)
        settings = CacheConfig.load().for_project(name, project_id)
        cache = None
        if not is_cache_disabled():
            backend = FolderCacheFactory().create(project_id, storage, settings, folders=self._cache_folders())
            # Selection asks for fresh rows from every job, including unchanged siblings.
            cache = CachedAnnotations(backend, read=False)
        self.projects[project_id] = _Project(
            context,
            tasks,
            project_cloud_storage(client, project_id, name),
            cache,
            roots,
            settings.ignored_prefix,
        )
        self.roots.append(roots)
        return ObservedProject(
            type="cvat-project",
            project_id=project_id,
            host=client.host,
            organization=client.organization,
            ignored_task_ids=sorted(ignored),
            tasks=observed,
        )

    def read(self, source: ObservedSource, task_id: int | None = None) -> tuple[ObservedSource, pd.DataFrame]:
        """Read one selected task or exact object and attach its observed identity."""
        if isinstance(source, ObservedObject):
            with phase(f"S3 GET {source.uri}"):
                observed_object, frame = read_object(source)
                self.roots.extend(cache_projects_for_paths(frame, resolve_cache_locations().folders))
                return observed_object, frame
        client = self.client
        if client is None or task_id is None:
            raise ManagedDatasetError("A task read needs an inspected CVAT project and task ID")
        project = self.projects[source.project_id]
        with phase(f"CVAT project {source.project_id}: read task {task_id}"):
            observed = next(task for task in source.tasks if task.task_id == task_id)
            task = project.tasks[task_id]
            fetched = client.fetch_task_through(client.api, task, project.context, project.cache)
            if fetched is TaskSkip.NO_DATA:
                raise ManagedDatasetError(f"CVAT task {task_id} lost its data during fetch. Retry the update.")
            if isinstance(fetched, TaskSkip) or not fetched[0].issues_complete:
                raise ManagedDatasetError(f"Incomplete CVAT annotation read for task {task_id}")
            if regular_job_statuses(_jobs(client, task_id)) != observed.regular_job_statuses:
                raise ManagedDatasetError(f"CVAT task {task_id} changed during fetch. Retry the update.")
            result, _ = fetched
            populate_record_paths(result, project.storage, project.roots, project.ignored_prefix)
            for record in (*result.annotations, *result.deleted_images):
                if record.s3_image_path and project.storage:
                    record.s3_image_path = f"s3://{project.storage.bucket}/{record.s3_image_path}"
            rows = result.to_csv_rows() + [record.to_csv_row() for record in result.deleted_images]
            return source, pd.DataFrame(rows, columns=list(CSV_COLUMNS))


@contextmanager
def open_sources() -> Iterator[ManagedSources]:
    """Open each connection on first use and close it even on failed fetch."""
    with ExitStack() as stack:
        yield ManagedSources(stack)
