"""Task and job observations as the rows of ``tasks.csv``."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pydantic import ValidationError

from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.snapshot import (
    ObservedJob,
    ObservedObject,
    ObservedProject,
    ObservedSource,
    ObservedTask,
    ProjectObservation,
)

TASK_COLUMNS = (
    "source_index",
    "task_id",
    "task_status",
    "task_updated_at",
    "outcome",
    "job_id",
    "job_type",
    "start_frame",
    "stop_frame",
    "job_stage",
    "job_state",
    "job_updated_at",
)
_TASK_FIELDS = 5
_NO_JOB = ("",) * (len(TASK_COLUMNS) - _TASK_FIELDS)


def task_rows(sources: Sequence[ObservedSource]) -> list[tuple[str, ...]]:
    """Write one row per job and one marker row per task without jobs, in ID order."""
    rows: list[tuple[str, ...]] = []
    for index, source in enumerate(sources):
        if not isinstance(source, ObservedProject):
            continue
        for task in sorted(source.tasks, key=lambda task: task.task_id):
            head = (str(index), str(task.task_id), task.status, task.updated_at, task.outcome)
            if not task.jobs:
                rows.append((*head, *_NO_JOB))
            rows.extend(
                (
                    *head,
                    str(job.job_id),
                    job.type,
                    str(job.start_frame),
                    str(job.stop_frame),
                    job.stage,
                    job.state,
                    job.updated_at,
                )
                for job in sorted(task.jobs, key=lambda job: job.job_id)
            )
    return rows


class TaskRowError(ManagedDatasetError):
    """One row of the task inventory cannot be read."""

    def __init__(self, position: int, reason: str) -> None:
        """Locate the row by its line in the file, counting the header."""
        super().__init__(f"tasks.csv, row {position}: {reason}")
        self.position, self.reason = position, reason


def _refuse(position: int, reason: str) -> TaskRowError:
    return TaskRowError(position, reason)


def _integer(cell: str, position: int, column: str) -> int:
    """Read the canonical decimal form, so one identity has one spelling."""
    if not cell.isascii() or not cell.isdecimal() or (cell != "0" and cell.startswith("0")):
        raise _refuse(position, f"{column} must be a whole number.")
    return int(cell)


def _fields(error: ValidationError) -> str:
    return ", ".join(sorted({str(item["loc"][0]) for item in error.errors(include_input=False) if item["loc"]}))


def _job(cells: Sequence[str], position: int) -> ObservedJob:
    identity, kind, start, stop, stage, state, updated_at = cells
    first, last = _integer(start, position, "start_frame"), _integer(stop, position, "stop_frame")
    if last < first:
        raise _refuse(position, "stop_frame precedes start_frame.")
    try:
        return ObservedJob(
            job_id=_integer(identity, position, "job_id"),
            type=kind,
            start_frame=first,
            stop_frame=last,
            stage=stage,
            state=state,
            updated_at=updated_at,
        )
    except ValidationError as error:
        raise _refuse(position, f"invalid job fields {_fields(error)}.") from None


@dataclass
class _Task:
    """The rows read so far for one task of one source."""

    row: int
    head: tuple[str, ...]
    jobs: list[ObservedJob] = field(default_factory=list)
    jobless: bool = False

    def add(self, cells: tuple[str, ...], position: int) -> ObservedJob | None:
        """Accept one job, or the marker of a task that has none."""
        marker = cells == _NO_JOB
        if self.jobless or (marker and self.jobs):
            raise _refuse(position, "a row without job fields must be the only row of its task.")
        if marker:
            self.jobless = True
            return None
        if "" in cells:
            raise _refuse(position, "incomplete job fields.")
        job = _job(cells, position)
        self.jobs.append(job)
        return job

    def observed(self, task_id: int) -> ObservedTask:
        """Build the task model from the fields its rows repeat."""
        _, _, status, updated_at, outcome = self.head
        record = {
            "task_id": task_id,
            "status": status,
            "updated_at": updated_at,
            "outcome": outcome,
            "jobs": sorted(self.jobs, key=lambda job: job.job_id),
        }
        try:
            return ObservedTask.model_validate(record)
        except ValidationError as error:
            raise _refuse(self.row, f"invalid task fields {_fields(error)}.") from None


def observed_tasks(
    rows: Iterable[Sequence[str]], sources: Sequence[ProjectObservation | ObservedObject]
) -> dict[int, list[ObservedTask]]:
    """Rebuild every observed task, keyed by the zero-based position of its CVAT project source."""
    tasks: dict[tuple[int, int], _Task] = {}
    jobs: set[tuple[str, int]] = set()
    for position, cells in enumerate(rows, 2):
        if len(cells) != len(TASK_COLUMNS):
            raise _refuse(position, f"expected {len(TASK_COLUMNS)} fields.")
        index = _integer(cells[0], position, "source_index")
        source = sources[index] if index < len(sources) else None
        if not isinstance(source, ProjectObservation):
            raise _refuse(position, "source_index does not refer to a CVAT project in snapshot.yaml.")
        head = tuple(cells[:_TASK_FIELDS])
        task = tasks.setdefault((index, _integer(cells[1], position, "task_id")), _Task(position, head))
        if task.head != head:
            raise _refuse(position, f"task fields disagree with row {task.row} of the same task.")
        job = task.add(tuple(cells[_TASK_FIELDS:]), position)
        if job is None:
            continue
        if (source.host, job.job_id) in jobs:
            raise _refuse(position, "duplicate job_id on one CVAT server.")
        jobs.add((source.host, job.job_id))
    result: dict[int, list[ObservedTask]] = {
        index: [] for index, source in enumerate(sources) if isinstance(source, ProjectObservation)
    }
    for (index, task_id), task in sorted(tasks.items()):
        result[index].append(task.observed(task_id))
    return result
