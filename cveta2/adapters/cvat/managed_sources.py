"""CVAT source metadata and full original task capture for managed datasets."""

import pandas as pd
from loguru import logger

from cveta2.adapters.execution.concurrency import run_concurrent
from cveta2.application.ports.cvat import CvatApiPort
from cveta2.application.ports.execution import ConcurrentRunner
from cveta2.application.ports.managed_sources import ProjectState, TaskAssembler
from cveta2.domain.errors import TaskDataNotUploadedError, no_data_skip_notice
from cveta2.domain.managed.evidence import labels_fingerprint
from cveta2.domain.managed.models import ManagedError, TaskSnapshot
from cveta2.domain.models import CSV_COLUMNS, LabelInfo, TaskInfo


class CvatSources:
    """Read existing API DTOs without leaking SDK types into managed workflows."""

    def __init__(
        self, api: CvatApiPort, assembler: TaskAssembler, *, runner: ConcurrentRunner = run_concurrent
    ) -> None:
        """Receive an already scoped API connection from composition."""
        self._api = api
        self._assembler = assembler
        self._runner = runner
        self._labels: dict[int, list[LabelInfo]] = {}
        self._tasks: dict[tuple[int, int], TaskInfo] = {}

    def inspect_project(self, project_id: int) -> ProjectState:
        """List live metadata and labels, without reading any annotations."""
        labels = self._api.get_project_labels(project_id)
        tasks = self._api.get_project_tasks(project_id)
        self._labels[project_id] = labels
        for task in tasks:
            if task.project_id != project_id:
                raise ManagedError(f"CVAT returned task {task.id} outside project {project_id}")
            self._tasks[project_id, task.id] = task

        def inspect(task: TaskInfo) -> TaskSnapshot:
            jobs = self._api.get_task_jobs(task.id)
            completed = (
                task.status == "completed"
                and bool(jobs)
                and all(job.stage == "acceptance" and job.state == "completed" for job in jobs)
            )
            return TaskSnapshot(id=task.id, updated_date=task.updated_date, completed=completed)

        outcomes = self._runner(tasks, inspect, max_workers=1, catch=(), desc="Inspecting tasks", unit="task")
        snapshots = [outcome for outcome in outcomes if isinstance(outcome, TaskSnapshot)]
        return ProjectState(
            tasks=snapshots,
            labels_fingerprint=labels_fingerprint(labels),
            labels=sorted(labels, key=lambda label: label.id),
            task_names={task.id: task.name for task in tasks},
        )

    def read_task(self, project_id: int, task: TaskSnapshot) -> TaskSnapshot | None:
        """Capture annotations, deletions, jobs and issues as complete task evidence.

        Returns ``None``, after one notice, for a task without uploaded data.
        """
        task_info = self._tasks.get((project_id, task.id))
        if task_info is None or project_id not in self._labels:
            raise ManagedError("Inspect the CVAT project before reading its tasks")
        labels = self._labels[project_id]
        label_names = {label.id: label.name for label in labels}
        attr_names = {attribute.id: attribute.name for label in labels for attribute in label.attributes}
        try:
            data = self._api.get_task_data_meta(task.id)
        except TaskDataNotUploadedError:
            logger.warning(no_data_skip_notice(task_info.id, task_info.name))
            return None
        annotations = self._api.get_task_annotations(task.id)
        jobs = self._api.get_task_jobs(task.id)
        issues = self._api.get_task_issues(task.id)
        records, deleted = self._assembler(
            task_info,
            data,
            annotations,
            label_names,
            attr_names,
            issues,
            jobs,
        )
        current = self._api.get_task(task.id)
        if current.project_id != project_id or current.updated_date != task.updated_date:
            raise ManagedError(f"CVAT task changed during capture: {project_id}/{task.id}")
        columns = list(CSV_COLUMNS)
        empty = pd.DataFrame(columns=columns).to_csv(index=False, lineterminator="\n")
        tables = {
            "dataset.csv": pd.DataFrame([record.to_csv_row() for record in records], columns=columns).to_csv(
                index=False, lineterminator="\n"
            ),
            "obsolete.csv": empty,
            "in_progress.csv": empty,
            "deleted.csv": pd.DataFrame([record.to_csv_row() for record in deleted], columns=columns).to_csv(
                index=False, lineterminator="\n"
            ),
        }
        completed = (
            current.status == "completed"
            and bool(jobs)
            and all(job.stage == "acceptance" and job.state == "completed" for job in jobs)
        )
        if completed != task.completed:
            raise ManagedError(f"CVAT task completion changed during capture: {task.id}")
        return TaskSnapshot(
            id=task.id,
            updated_date=task.updated_date,
            completed=completed,
            tables=tables,
        )
