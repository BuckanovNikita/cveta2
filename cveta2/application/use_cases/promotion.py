"""Annotation promotion: move the ready annotation of a task from stage annotation to acceptance.

A task qualifies when it has jobs and every job, of any type, is
``completed`` at stage ``annotation`` or ``acceptance`` with at least one
at ``annotation``. The checks that guard a CVAT change (opening the task
cache, which requires a readable shared cache folder, and clearing the
task's cache entry) run only for a task that qualifies, so a project
with nothing to promote gains no new way to fail.
"""

from collections.abc import Callable, Collection
from contextlib import AbstractContextManager
from dataclasses import dataclass

from loguru import logger

from cveta2.application.client import ApplicationClient
from cveta2.application.client.shared import _is_rate_limited
from cveta2.application.ports.cache import TaskCache
from cveta2.application.ports.execution import ConcurrentRunner
from cveta2.domain.errors import CacheFoldersUnavailableError, CvatApiError, Cveta2Error
from cveta2.domain.models import TaskInfo

OPT_OUT_HINT = (
    " Чтобы продолжить без принятия готовой разметки,"
    " повторите с --no-skip-validation (в Python: skip_validation=False)."
)


@dataclass(frozen=True)
class PromotionDependencies:
    """Effects and policies of one promotion run.

    *open_cache* returns the task cache used for strict invalidation and
    raises ``CacheFoldersUnavailableError`` when shared cache folders are
    configured and none can be read. It is called at most once per run,
    and only when a task has jobs to promote. *stop_on_read_failure* stops
    the run on any failed job read instead of warning and leaving the task
    alone.
    """

    runner: ConcurrentRunner
    workers: int
    open_cache: Callable[[], TaskCache]
    lock_factory: Callable[[], AbstractContextManager[object]]
    stop_on_read_failure: bool = False


def promote_completed_annotations(
    client: ApplicationClient,
    project_id: int,
    ignored_task_ids: Collection[int],
    *,
    deps: PromotionDependencies,
) -> None:
    """Promote every qualifying task of *project_id* that is not in *ignored_task_ids*.

    The first failed change stops the run: tasks that have not started are
    cancelled, a worker that is changing a task finishes it, and changes
    already made in CVAT stay. Each moved job is logged at once.
    """
    try:
        tasks = client.list_project_tasks(project_id)
    except Cveta2Error as error:
        raise Cveta2Error(f"Не удалось получить задачи проекта {project_id}: {error}") from error
    ignored = set(ignored_task_ids)
    tasks = [task for task in tasks if task.id not in ignored]
    cache = _SharedCache(project_id, deps)

    def promote(task: TaskInfo) -> None:
        """Promote one task when it qualifies."""
        _promote_task(client, task, cache, stop_on_read_failure=deps.stop_on_read_failure)

    # Propagate failures after waiting for in-flight workers; no fetch or output
    # may start until the entire promotion phase succeeds.
    deps.runner(
        tasks,
        promote,
        max_workers=deps.workers,
        catch=(),
        desc="Accepting completed annotations",
        unit="task",
    )


class _SharedCache:
    """Open the task cache once for all workers and give every caller the same outcome.

    The first caller opens it under the lock; the cache or the exception it
    raised is stored, and later callers get the stored cache or the same
    exception without opening it again.
    """

    def __init__(self, project_id: int, deps: PromotionDependencies) -> None:
        """Hold the opener and the lock; nothing is opened yet."""
        self._project_id = project_id
        self._open_cache = deps.open_cache
        self._lock = deps.lock_factory()
        self._cache: TaskCache | None = None
        self._failure: Exception | None = None

    def get(self) -> TaskCache:
        """Return the cache, opening it on the first call."""
        with self._lock:
            if self._failure is not None:
                raise self._failure
            if self._cache is None:
                self._cache = self._open()
            return self._cache

    def _open(self) -> TaskCache:
        """Open the cache and store a failure for later callers."""
        try:
            return self._open_cache()
        except CacheFoldersUnavailableError as error:
            # Keeps its own advice: with the cache on, the opt-out stops on the same folders.
            self._failure = error
            raise
        except (Cveta2Error, OSError) as error:
            self._failure = Cveta2Error(
                f"Не удалось открыть кэш аннотаций проекта {self._project_id}: {error}." + OPT_OUT_HINT
            )
            raise self._failure from error
        except Exception as error:
            self._failure = error
            raise


def _promote_task(
    client: ApplicationClient, task: TaskInfo, cache: _SharedCache, *, stop_on_read_failure: bool
) -> None:
    """Read the task's jobs and, when it qualifies, invalidate its cache entry before the first job change."""
    try:
        jobs = client.api.get_task_jobs(task.id)
    except Cveta2Error as error:
        if isinstance(error, CvatApiError) and _is_rate_limited(error):
            raise Cveta2Error(
                f"CVAT ограничивает частоту запросов (HTTP 429) на задаче {task.id}, повторы исчерпаны: "
                f"готовая разметка не проверена. Уменьшите CVETA2_CVAT_WORKERS и повторите запуск. Причина: {error}"
            ) from error
        if stop_on_read_failure:
            raise Cveta2Error(f"Не удалось получить jobs задачи {task.id}: {error}") from error
        logger.warning(f"Не удалось получить jobs задачи {task.id}: {error}. Готовая разметка этой задачи не принята.")
        return
    if not jobs or any(job.state != "completed" or job.stage not in {"annotation", "acceptance"} for job in jobs):
        return
    pending = [job for job in jobs if job.stage == "annotation"]
    if not pending:
        return
    task_cache = cache.get()
    try:
        # Strict pre-invalidation keeps a partial PATCH failure retryable even
        # when CVAT leaves updated_date unchanged. A failed delete precedes writes.
        task_cache.invalidate(task.id, strict=True)
    except (Cveta2Error, OSError) as error:
        raise Cveta2Error(f"Не удалось очистить кэш задачи {task.id}: {error}." + OPT_OUT_HINT) from error
    for job in pending:
        try:
            client.api.update_job(job.id, stage="acceptance", state="completed")
        except Cveta2Error as error:
            if isinstance(error, CvatApiError) and _is_rate_limited(error):
                raise Cveta2Error(
                    f"CVAT ограничивает частоту запросов (HTTP 429) на job {job.id} задачи {task.id}, "
                    "повторы исчерпаны. Уже принятые job остаются на stage acceptance. "
                    f"Уменьшите CVETA2_CVAT_WORKERS и повторите запуск. Причина: {error}"
                ) from error
            raise Cveta2Error(f"Не удалось принять job {job.id} задачи {task.id}: {error}." + OPT_OUT_HINT) from error
        logger.info(f"Задача {task.id}: job {job.id} переведён на stage acceptance.")
