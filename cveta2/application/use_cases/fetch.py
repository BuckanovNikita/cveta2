"""Fetch pipeline orchestration: cache loop, per-task CSVs, download, outputs.

Pure orchestration over :class:`CvatClient` — no prompts, no ``sys.exit``.
The CLI layer resolves interactive inputs (project, task selector, image
directory) before calling in; the public API calls in directly.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import pandas as pd
from loguru import logger

from cveta2.application.client import ApplicationClient as CvatClient
from cveta2.application.client.job_cache import CachedAnnotations
from cveta2.application.client.shared import FetchContext, TaskSkip
from cveta2.application.ports.cache import CacheFactory, TaskCache
from cveta2.application.ports.cache_folders import CacheFolders
from cveta2.application.ports.execution import ConcurrentRunner
from cveta2.application.ports.workflow_files import FetchFiles
from cveta2.application.settings import CacheProjectSettings
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.models import (
    CSV_COLUMNS,
    ProjectAnnotations,
    TaskAnnotations,
    TaskInfo,
)
from cveta2.domain.partition import PartitionResult, partition_annotations_df
from cveta2.domain.storage import CloudStorageInfo


@dataclass(frozen=True)
class FetchDependencies:
    """Resolved policies and outgoing effects for a fetch invocation."""

    caches: CacheFactory
    files: FetchFiles
    runner: ConcurrentRunner
    clock: Callable[[], float]
    lock_factory: Callable[[], AbstractContextManager[object]]
    cache_settings: CacheProjectSettings
    cache_enabled: bool = True
    cvat_workers: int = 1
    cache_folders: CacheFolders | None = None
    images_relpath: PurePosixPath | None = None


@dataclass(frozen=True)
class FetchTarget:
    """What a fetch runs against: the project, and where its output goes.

    Separate from :class:`FetchOptions`, which carries how the fetch
    behaves. The four fields travel together through every function in
    this module, so passing them individually was what made the
    signatures wide.
    """

    project_id: int
    project_name: str
    output_dir: Path
    cs_info: CloudStorageInfo | None = None


@dataclass(frozen=True)
class FetchOptions:
    """Options for the fetch pipeline (all inputs already resolved)."""

    completed_only: bool = False
    skip_validation: bool = False
    task_selector: list[int | str] | None = None
    ignore_task_ids: set[int] | None = None
    silent_task_ids: set[int] | None = None
    use_cache: bool = True
    force: bool = False
    save_tasks: bool = False
    images_dir: Path | None = None
    raw: bool = False
    config_path: Path | None = None
    images_to_cache_folders: bool = False


def fetch_project(
    client: CvatClient,
    target: FetchTarget,
    options: FetchOptions,
    *,
    deps: FetchDependencies,
) -> PartitionResult:
    """Full-project fetch: partition outputs and optional raw.csv.

    Writes dataset/obsolete/in_progress/deleted CSVs (plus raw.csv when
    ``options.raw``) into ``target.output_dir`` and returns the partition.
    """
    fetch_started = deps.clock()
    output_dir = target.output_dir
    if options.skip_validation:
        started = deps.clock()
        _promote_completed_annotations(client, target, options, deps=deps)
        logger.info(f"Принятие завершённой разметки: прошло {deps.clock() - started:.1f} с")
    result = _fetch_core(client, target, options, prune_cache=True, require_data=False, deps=deps)

    if options.raw:
        started = deps.clock()
        deps.files.write_raw_csv(result, output_dir)
        logger.info(f"Запись raw.csv: прошло {deps.clock() - started:.1f} с")

    started = deps.clock()
    df = pd.DataFrame(result.to_csv_rows(), columns=list(CSV_COLUMNS))
    partition = partition_annotations_df(df, result.deleted_images)
    deps.files.write_partition_csvs(partition, output_dir)
    logger.info(f"Партиционирование и запись CSV: прошло {deps.clock() - started:.1f} с")
    logger.info(f"Выгрузка завершена: прошло {deps.clock() - fetch_started:.1f} с")

    return partition


def _promote_completed_annotations(
    client: CvatClient,
    target: FetchTarget,
    options: FetchOptions,
    *,
    deps: FetchDependencies,
) -> None:
    """Accept eligible tasks before normal fetch applies completion filtering."""
    if deps.cache_folders is not None:
        # No task changes while no shared cache folder can be read; this holds with the cache disabled too.
        deps.cache_folders.require(write=False)
    try:
        tasks = client.list_project_tasks(target.project_id)
    except Cveta2Error as error:
        raise Cveta2Error(f"Не удалось получить задачи проекта {target.project_id}: {error}") from error
    tasks = [t for t in tasks if t.id not in (options.ignore_task_ids or set())]
    settings = deps.cache_settings
    cache = _build_task_cache(client, target.project_id, options, settings, deps=deps)
    if cache is None:
        # Disabled caching still leaves old local entries from earlier runs.
        cache = deps.caches.create(target.project_id, None, settings, local_only=True, folders=deps.cache_folders)

    def promote(task: TaskInfo) -> None:
        """Perform the declared workflow operation."""
        _promote_task(client, task, cache)

    # Propagate failures after waiting for in-flight workers; no fetch or output
    # may start until the entire promotion phase succeeds.
    deps.runner(
        tasks,
        promote,
        max_workers=deps.cvat_workers,
        catch=(),
        desc="Accepting completed annotations",
        unit="task",
    )


def _promote_task(
    client: CvatClient,
    task: TaskInfo,
    cache: TaskCache,
) -> None:
    """Check every job and invalidate before the first sequential mutation."""
    try:
        jobs = client.api.get_task_jobs(task.id)
    except Cveta2Error as error:
        raise Cveta2Error(f"Не удалось получить jobs задачи {task.id}: {error}") from error
    if not jobs or any(job.state != "completed" or job.stage not in {"annotation", "acceptance"} for job in jobs):
        return
    pending = [job for job in jobs if job.stage == "annotation"]
    if not pending:
        return
    try:
        # Strict pre-invalidation keeps a partial PATCH failure retryable even
        # when CVAT leaves updated_date unchanged. A failed delete precedes writes.
        cache.invalidate(task.id, strict=True)
    except (Cveta2Error, OSError) as error:
        raise Cveta2Error(f"Не удалось очистить кэш задачи {task.id}: {error}") from error
    try:
        for job in pending:
            client.api.update_job(job.id, stage="acceptance", state="completed")
    except Cveta2Error as error:
        raise Cveta2Error(f"Не удалось принять job {job.id} задачи {task.id}: {error}") from error


def fetch_selected_tasks(
    client: CvatClient,
    target: FetchTarget,
    options: FetchOptions,
    *,
    deps: FetchDependencies,
) -> ProjectAnnotations:
    """Selected-tasks fetch: writes dataset.csv + deleted.csv, returns result."""
    fetch_started = deps.clock()
    result = _fetch_core(client, target, options, prune_cache=False, require_data=True, deps=deps)
    started = deps.clock()
    deps.files.write_dataset_and_deleted(result, target.output_dir)
    logger.info(f"Запись CSV: прошло {deps.clock() - started:.1f} с")
    logger.info(f"Выгрузка завершена: прошло {deps.clock() - fetch_started:.1f} с")
    return result


def _fetch_core(  # noqa: PLR0913
    client: CvatClient,
    target: FetchTarget,
    options: FetchOptions,
    *,
    deps: FetchDependencies,
    prune_cache: bool,
    require_data: bool,
) -> ProjectAnnotations:
    """Shared fetch flow: prepare, cache loop, prune, download, path population.

    With *require_data*, a run whose every selected task has no uploaded data
    fails instead of producing empty output: the user asked for those tasks.
    """
    project_id, project_name = target.project_id, target.project_name
    started = deps.clock()
    ctx = client.prepare_fetch(
        project_id,
        completed_only=options.completed_only,
        ignore_task_ids=options.ignore_task_ids,
        silent_task_ids=options.silent_task_ids,
        task_selector=options.task_selector,
        project_name=project_name,
    )
    logger.info(f"Отбор задач: {len(ctx.tasks)} к загрузке; прошло {deps.clock() - started:.1f} с")

    started = deps.clock()
    cache_settings = deps.cache_settings
    cache = _build_task_cache(client, project_id, options, cache_settings, deps=deps)
    _require_cache_folders(
        deps,
        needed=(cache is not None and deps.cache_folders is not None) or options.images_to_cache_folders,
        images_to_folders=options.images_to_cache_folders,
    )
    if cache is not None:
        legacy = cache.remove_legacy_entries()
        if legacy:
            logger.info(f"Кэш аннотаций: удалено записей старого формата: {legacy}")
    source = None if cache is None else CachedAnnotations(cache, read=not options.force)
    logger.info(f"Подготовка кэша аннотаций: прошло {deps.clock() - started:.1f} с")

    result = _fetch_and_save_tasks(
        client,
        ctx,
        target.output_dir,
        source,
        save_tasks=options.save_tasks,
        require_data=require_data,
        deps=deps,
    )

    if cache is not None and prune_cache and ctx.all_task_ids is not None:
        started = deps.clock()
        pruned = cache.prune(set(ctx.all_task_ids))
        if pruned:
            logger.info(f"Кэш аннотаций: удалено устаревших записей: {pruned}")
        logger.info(f"Очистка кэша аннотаций: прошло {deps.clock() - started:.1f} с")

    folders, images_relpath = deps.cache_folders, deps.images_relpath
    image_dirs: Path | list[Path] | None = options.images_dir
    if options.images_to_cache_folders and folders is not None and images_relpath is not None:
        started = deps.clock()
        stats = client.download_images_to_folders(
            result,
            folders,
            images_relpath,
            project_id=project_id,
            project_cloud_storage=target.cs_info,
            ignored_prefix=cache_settings.ignored_prefix,
        )
        logger.info(f"Изображения: {stats.summary()}; прошло {deps.clock() - started:.1f} с")
        # Read after the download: a folder switched off during it no longer names a path.
        image_dirs = [root / images_relpath for root in folders.readable()]
    elif options.images_dir is not None:
        started = deps.clock()
        stats = client.download_images(
            result,
            options.images_dir,
            project_id=project_id,
            project_cloud_storage=target.cs_info,
            ignored_prefix=cache_settings.ignored_prefix,
        )
        logger.info(f"Изображения: {stats.summary()}; прошло {deps.clock() - started:.1f} с")
    started = deps.clock()
    deps.files.populate_record_paths(
        result,
        target.cs_info,
        image_dirs,
        ignored_prefix=cache_settings.ignored_prefix,
    )
    logger.info(f"Пути изображений: прошло {deps.clock() - started:.1f} с")

    return result


def _build_task_cache(
    client: CvatClient,
    project_id: int,
    options: FetchOptions,
    cache_settings: CacheProjectSettings,
    *,
    deps: FetchDependencies,
) -> TaskCache | None:
    """Build the task-annotation cache for a fetch run.

    ``use_cache=False`` (``--no-cache``) or ``CVETA2_DISABLE_CACHE=true``
    disables caching entirely.  The S3 backend uses the project's CVAT
    cloud storage prefix (never a sync-root override) unless the
    ``cache.projects.<name>.task_cache_s3`` setting points elsewhere, so
    all users share one cache location.  With shared cache folders the
    entries live in every folder and not in the personal directory.
    """
    if not options.use_cache or not deps.cache_enabled:
        return None
    return deps.caches.create(
        project_id, client.detect_project_cloud_storage(project_id), cache_settings, folders=deps.cache_folders
    )


def _require_cache_folders(deps: FetchDependencies, *, needed: bool, images_to_folders: bool) -> None:
    """Stop a fetch that needs its shared cache folders while none can be read.

    Readable folders that cannot be written keep the fetch going: it warns
    once that this run saves nothing new in them. With *images_to_folders*
    that covers the images; otherwise they go to another directory and
    only the annotation entries are concerned.
    """
    folders = deps.cache_folders
    if not needed or folders is None:
        return
    folders.require(write=False)
    if folders.writable():
        return
    if images_to_folders:
        logger.warning(
            "Ни один общий каталог кэша не доступен для записи: "
            "новые изображения и записи кэша аннотаций в этом запуске не сохраняются."
        )
    else:
        logger.warning(
            "Ни один общий каталог кэша не доступен для записи: "
            "новые записи кэша аннотаций в этом запуске не сохраняются в общие каталоги кэша."
        )


@dataclass
class _FetchStats:
    """Cache-hit vs live-fetch counts and elapsed seconds for the fetch loop.

    Several tasks are fetched at once, so the counters are shared across
    threads and every update goes through the lock: a bare ``+=`` is a
    read-modify-write and would lose totals under contention.
    """

    lock: AbstractContextManager[object] = field(repr=False)
    cache_hits: int = 0
    fetched: int = 0
    hit_seconds: float = 0.0
    fetch_seconds: float = 0.0
    skipped_seconds: float = 0.0
    skipped_task_ids: list[int] = field(default_factory=list)
    no_data_task_ids: list[int] = field(default_factory=list)
    degraded_task_ids: list[int] = field(default_factory=list)

    def record_hit(self, seconds: float) -> None:
        """Perform the declared workflow operation."""
        with self.lock:
            self.cache_hits += 1
            self.hit_seconds += seconds

    def record_fetch(self, seconds: float) -> None:
        """Perform the declared workflow operation."""
        with self.lock:
            self.fetched += 1
            self.fetch_seconds += seconds

    def record_skip(self, task_id: int, seconds: float) -> None:
        """Record an unsuccessful task separately from completed live fetches."""
        with self.lock:
            self.skipped_task_ids.append(task_id)
            self.skipped_seconds += seconds

    def record_no_data(self, task_id: int) -> None:
        """Record a task without uploaded data apart from failure skips."""
        with self.lock:
            self.no_data_task_ids.append(task_id)

    def record_degraded(self, task_id: int) -> None:
        """Record incomplete issues without double-counting the fetched task."""
        with self.lock:
            self.degraded_task_ids.append(task_id)

    def log_summary(self, elapsed: float) -> None:
        """Distinguish stage wall time from overlapping worker-duration sums."""
        logger.info(
            f"Обработка задач: прошло {elapsed:.1f} с; "
            f"из кэша: {self.cache_hits}, загружено с CVAT: {self.fetched}, "
            f"без данных: {len(self.no_data_task_ids)}, "
            f"пропущено: {len(self.skipped_task_ids)}, "
            f"неполные issues: {len(self.degraded_task_ids)}. "
            f"Суммы времени работников: кэш {self.hit_seconds:.1f} с, "
            f"CVAT {self.fetch_seconds:.1f} с, пропуски {self.skipped_seconds:.1f} с "
            "(суммарное время работников, не длительность этапа)"
        )
        if self.skipped_task_ids:
            logger.warning(
                f"Пропущены задачи ({len(self.skipped_task_ids)}): {sorted(self.skipped_task_ids)}; выгрузка неполная"
            )
        if self.degraded_task_ids:
            logger.warning(
                f"Неполные issues в задачах ({len(self.degraded_task_ids)}): "
                f"{sorted(self.degraded_task_ids)}; сведения об issues отсутствуют"
            )


def _retrieve_task(  # noqa: PLR0913
    client: CvatClient,
    task: TaskInfo,
    ctx: FetchContext,
    source: CachedAnnotations | None,
    stats: _FetchStats,
    *,
    deps: FetchDependencies,
) -> TaskAnnotations | None:
    """Return a task's annotations, its shapes through *source* when caching, updating *stats*.

    A task counts as a cache hit when none of its shapes had to be
    downloaded. Returns ``None`` when the fetch skipped the task: it has no
    uploaded data yet, or CVAT answered 5xx. Only raw shapes are cached, so
    shared S3 entries stay machine-independent.
    """
    started = deps.clock()
    fetched = client.fetch_task_through(client.api, task, ctx, source)
    if fetched is TaskSkip.NO_DATA:
        stats.record_no_data(task.id)
        return None
    if fetched is TaskSkip.SERVER_ERROR:
        stats.record_skip(task.id, deps.clock() - started)
        return None
    result, from_cache = fetched
    if from_cache:
        stats.record_hit(deps.clock() - started)
    else:
        stats.record_fetch(deps.clock() - started)
    if not result.issues_complete:
        stats.record_degraded(task.id)
    return result


def _fetch_and_save_tasks(  # noqa: PLR0913
    client: CvatClient,
    ctx: FetchContext,
    output_dir: Path,
    source: CachedAnnotations | None,
    *,
    deps: FetchDependencies,
    save_tasks: bool,
    require_data: bool = False,
) -> ProjectAnnotations:
    """Fetch tasks in parallel, optionally saving CSVs into ``output_dir/.tasks/``.

    Up to ``deps.cvat_workers`` tasks are in flight at once; each is a handful
    of CVAT round-trips that spend nearly all their time waiting.  Results are
    returned in task order regardless of completion order, so the merged
    output does not depend on which task happened to finish first.

    Finished jobs' shapes are served from *source*'s cache when possible. Only
    *save_tasks* accesses ``.tasks/``: an ordinary fetch leaves a pre-existing
    directory untouched, including files belonging to previous runs.

    Returns the merged :class:`ProjectAnnotations` from all fetched tasks.
    With *require_data*, raises when no selected task had uploaded data.
    """
    started = deps.clock()
    stats = _FetchStats(lock=deps.lock_factory())
    if not ctx.tasks:
        logger.warning("Нет задач для выгрузки.")
        stats.log_summary(deps.clock() - started)
        return TaskAnnotations.merge([])

    tasks_dir = deps.files.prepare_tasks(output_dir) if save_tasks else None

    def process(task: TaskInfo) -> TaskAnnotations | None:
        """Perform the declared workflow operation."""
        result = _retrieve_task(client, task, ctx, source, stats, deps=deps)
        if result is not None and tasks_dir is not None:
            deps.files.write_task_csv(task, result, tasks_dir)
        return result

    # catch=(): a failure that got this far is already past the retry budget
    # and the 5xx skip, so it aborts the fetch exactly as it did serially.
    outcomes = deps.runner(
        ctx.tasks,
        process,
        max_workers=deps.cvat_workers,
        catch=(),
        desc="Processing tasks",
        unit="task",
    )
    task_results = [r for r in outcomes if isinstance(r, TaskAnnotations)]
    result = TaskAnnotations.merge(task_results)
    stats.log_summary(deps.clock() - started)
    if require_data and stats.no_data_task_ids and len(stats.no_data_task_ids) == len(ctx.tasks):
        task_ids = ", ".join(f"#{task_id}" for task_id in sorted(stats.no_data_task_ids))
        raise Cveta2Error(
            f"В выбранных задачах ({task_ids}) в CVAT ещё не загружены данные — выгружать нечего. "
            "Повторите выгрузку, когда данные будут загружены."
        )
    return result
