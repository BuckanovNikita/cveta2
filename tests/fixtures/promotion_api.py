"""Stateful CVAT fake for annotation promotion: job updates persist and drive task status."""

from dataclasses import replace
from typing import TYPE_CHECKING, override

from cveta2.application.ports.dtos import RawAnnotations, RawDataMeta, RawFrame, RawJob
from cveta2.domain.errors import CvatApiError
from cveta2.domain.models import ProjectInfo, TaskInfo
from cveta2.domain.storage import CloudStorageInfo
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.fixtures.fake_cvat_project import LoadedFixtures

if TYPE_CHECKING:
    from collections.abc import Callable

TASK_UPDATED_DATE = "2026-01-01T00:00:00+00:00"


class PromotionApi(FakeCvatApi):
    """Persist job updates and derive fresh task status without timestamp edits.

    Project 1, named ``promotion``, holds one task per key of *jobs*. A
    failure knob names the tasks or jobs whose calls fail:
    ``fail_job_reads`` on every read, ``fail_job_reads_once`` (task ID to
    HTTP status) on the first read only, ``fail_updates`` on every update
    with ``update_failure_status``. *cloud_storage* is the project's
    storage, as on ``FakeCvatApi``.
    """

    def __init__(self, jobs: dict[int, list[RawJob]], *, cloud_storage: CloudStorageInfo | None = None) -> None:
        """Create one unannotated frame per task, with controlled live jobs."""
        fixtures = LoadedFixtures(
            project=ProjectInfo(id=1, name="promotion"),
            tasks=[
                TaskInfo(
                    id=task_id,
                    name=f"task-{task_id}",
                    status="annotation",
                    subset="train",
                    updated_date=TASK_UPDATED_DATE,
                )
                for task_id in jobs
            ],
            labels=[],
            task_data={
                task_id: (
                    RawDataMeta(frames=[RawFrame(f"{task_id}.jpg", 10, 10)]),
                    RawAnnotations(),
                )
                for task_id in jobs
            },
        )
        super().__init__(fixtures, cloud_storage=cloud_storage)
        self.jobs = jobs
        self.job_reads: list[int] = []
        self.update_attempts: list[int] = []
        self.fail_job_reads: set[int] = set()
        self.fail_job_reads_once: dict[int, int] = {}
        self.fail_updates: set[int] = set()
        self.update_failure_status = 403
        self.fail_project_reads = False
        self.before_update: Callable[[int], None] | None = None
        self.completion_at_annotations: list[dict[int, bool]] = []

    @override
    def get_project_tasks(self, project_id: int) -> list[TaskInfo]:
        tasks = super().get_project_tasks(project_id)
        if self.fail_project_reads:
            raise CvatApiError("list denied", status_code=403)
        return [
            task.model_copy(
                update={
                    "status": "completed"
                    if self.jobs[task.id]
                    and all(job.stage == "acceptance" and job.state == "completed" for job in self.jobs[task.id])
                    else "annotation"
                }
            )
            for task in tasks
        ]

    @override
    def get_task_jobs(self, task_id: int) -> list[RawJob]:
        self._raise_if_failing("get_task_jobs", task_id)
        with self._lock:
            self.job_reads.append(task_id)
            once = self.fail_job_reads_once.pop(task_id, None)
        if once is not None:
            raise CvatApiError("jobs unavailable", status_code=once)
        if task_id in self.fail_job_reads:
            raise CvatApiError("jobs denied", status_code=403)
        return list(self.jobs[task_id])

    @override
    def get_task_annotations(self, task_id: int) -> RawAnnotations:
        self.completion_at_annotations.append(
            {
                task_id: bool(jobs) and all(job.stage == "acceptance" and job.state == "completed" for job in jobs)
                for task_id, jobs in self.jobs.items()
            }
        )
        return super().get_task_annotations(task_id)

    @override
    def update_job(self, job_id: int, *, stage: str | None = None, state: str | None = None) -> None:
        self.update_attempts.append(job_id)
        if self.before_update is not None:
            self.before_update(job_id)
        if job_id in self.fail_updates:
            raise CvatApiError("update denied", status_code=self.update_failure_status)
        with self._lock:
            super().update_job(job_id, stage=stage, state=state)
            for task_id, jobs in self.jobs.items():
                self.jobs[task_id] = [
                    replace(job, stage=stage or job.stage, state=state or job.state) if job.id == job_id else job
                    for job in jobs
                ]


def promotion_job(
    job_id: int,
    stage: str = "annotation",
    state: str = "completed",
    *,
    job_type: str = "annotation",
    frame: int = 0,
) -> RawJob:
    """Return a job of *stage* and *state*; the defaults qualify for promotion."""
    return RawJob(job_id, frame, frame, stage, state, job_type, TASK_UPDATED_DATE)
