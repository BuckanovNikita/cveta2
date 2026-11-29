"""Fake CvatApiPort implementation backed by loaded fixture data.

Used in tests to exercise the ``prepare_fetch`` / ``fetch_one_task``
pipeline without the real CVAT SDK.
"""

from __future__ import annotations

import dataclasses
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Self

from cveta2.application.ports.dtos import (
    RawAnnotations,
    RawDataMeta,
    RawFrame,
    RawIssue,
    RawShape,
)
from cveta2.domain.errors import CvatApiError, TaskDataNotUploadedError
from cveta2.domain.models import OrganizationInfo, ProjectInfo, TaskInfo
from tests.fixtures.fake_cvat_project import LoadedFixtures

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from cveta2.application.ports.dtos import (
        LabelPatch,
        NewIssue,
        NewShape,
        RawJob,
        UploadTaskSpec,
    )
    from cveta2.domain.models import LabelInfo
    from cveta2.domain.storage import CloudStorageInfo

_DEFAULT_FAIL_METHODS = ("get_task_data_meta", "get_task_annotations")

# The inverse of CVAT's status derivation, so a task seeded with a status
# hands out the jobs that would have produced it: CVAT reads a job at
# ``acceptance``/``completed`` as completed, one at ``annotation`` as
# annotation, and everything else as validation.
JOB_POSITION_BY_STATUS = {
    "completed": ("acceptance", "completed"),
    "validation": ("validation", "in progress"),
    "annotation": ("annotation", "new"),
}


def job_position_for_status(status: str) -> tuple[str, str]:
    """Return the ``(stage, state)`` a task of *status* would have."""
    return JOB_POSITION_BY_STATUS.get(status, ("annotation", "new"))


@dataclass
class RecordedWrites:
    """Everything a test can assert about the fake's write traffic."""

    created_tasks: list[UploadTaskSpec] = field(default_factory=list)
    shapes: dict[int, list[NewShape]] = field(default_factory=dict)
    issues: list[NewIssue] = field(default_factory=list)
    deleted_frames: dict[int, list[int]] = field(default_factory=dict)
    deleted_shapes: dict[int, list[RawShape]] = field(default_factory=dict)
    deleted_tasks: list[int] = field(default_factory=list)
    job_updates: list[tuple[int, str | None, str | None]] = field(default_factory=list)
    label_patches: dict[int, list[LabelPatch]] = field(default_factory=dict)


def _as_raw_shape(shape_id: int, shape: NewShape) -> RawShape:
    """Turn an uploaded shape into the form a read-back would return."""
    return RawShape(
        id=shape_id,
        type=shape.type,
        frame=shape.frame,
        label_id=shape.label_id,
        points=list(shape.points),
        occluded=False,
        z_order=0,
        rotation=0.0,
        source="manual",
        attributes=[],
        created_by="",
    )


class FakeCvatApi:
    """``CvatApiPort`` implementation that returns pre-built fixture data.

    Satisfies the ``CvatApiPort`` protocol structurally (duck-typing).
    Task-scoped methods can be made to fail for selected task ids via
    *fail_task_ids* / *fail_status* / *fail_methods*; every call to
    ``get_task_annotations`` is recorded in ``annotation_calls``.

    Write methods record their traffic on ``self.writes`` and keep the
    in-memory task store consistent (``create_task`` allocates an id,
    ``attach_task_data`` synthesizes frame metadata, ``set_deleted_frames``
    updates the stored ``data_meta``), so full upload flows run against the
    fake.  A ``MagicMock(spec=CvatApiPort)`` remains acceptable only for
    narrow single-method interaction tests (error injection, exact call-arg
    assertions where a one-line ``return_value`` beats fixture setup).

    *cloud_storage* is what ``get_project_cloud_storage`` reports for the
    project; the default ``None`` keeps every fetch local-only.

    Tasks in ``no_data_task_ids`` behave like CVAT tasks whose data was
    never uploaded: no jobs, and data and annotation reads raise
    :class:`TaskDataNotUploadedError`, which is what the SDK adapter turns
    CVAT's 400 into. Removing an id "uploads" the task's fixture data.

    The organization context follows CVAT's ``X-Organization`` header, which
    ``organization_header`` mirrors: ``None`` until ``set_organization`` is
    called (no header, as for a session opened without an organization),
    ``""`` after ``set_organization(None)`` (the personal workspace), else
    the slug. The fixture project and ``other_projects`` are not filtered by
    organization: they are listed in every context, unlike on CVAT, which
    lists only that organization under a slug and only the personal
    workspace under an empty header. ``organization_projects`` holds
    projects that belong to an organization, by slug: CVAT lists them with
    no header and with their own slug, never with an empty header or
    another slug.

    *flaky* makes any method fail its first N calls and then succeed, which
    is what a retry policy has to be tested against: ``call_counts`` then
    says how many attempts it actually took.  Mutations are guarded by a
    lock so concurrent callers cannot interleave a read-modify-write.
    """

    def __init__(  # noqa: PLR0913
        self,
        fixtures: LoadedFixtures,
        *,
        fail_task_ids: Collection[int] = frozenset(),
        fail_status: int = 500,
        fail_methods: Collection[str] = _DEFAULT_FAIL_METHODS,
        flaky: Mapping[str, int] | None = None,
        flaky_status: int = 429,
        flaky_retry_after: float | None = None,
        cloud_storage: CloudStorageInfo | None = None,
        no_data_task_ids: Collection[int] = frozenset(),
    ) -> None:
        """Unpack fixture data into internal stores (copies: writes stay local)."""
        self.no_data_task_ids = set(no_data_task_ids)
        self._project = fixtures.project
        self._tasks = list(fixtures.tasks)
        self._labels = fixtures.labels
        self._task_data = dict(fixtures.task_data)
        self._issues = dict(fixtures.issues or {})
        self._fail_task_ids = frozenset(fail_task_ids)
        self._fail_status = fail_status
        self._fail_methods = frozenset(fail_methods)
        self._flaky = dict(flaky or {})
        self._flaky_status = flaky_status
        self._flaky_retry_after = flaky_retry_after
        self._cloud_storage = cloud_storage
        self._lock = threading.Lock()
        self.call_counts: Counter[str] = Counter()
        self.annotation_calls: list[int] = []
        self.job_annotation_calls: list[int] = []
        # Per-task job lists that replace the default single job.
        self.jobs: dict[int, list[RawJob]] = {}
        self.writes = RecordedWrites()
        self.organizations: list[OrganizationInfo] = []
        self.organization: str | None = None
        self.organization_calls: list[str | None] = []
        self.organization_header: str | None = None
        self.other_projects: list[ProjectInfo] = []
        self.organization_projects: dict[str, list[ProjectInfo]] = {}

    @classmethod
    def from_tasks(
        cls,
        tasks: list[TaskInfo],
        *,
        project_name: str = "fake",
        other_projects: Sequence[ProjectInfo] = (),
    ) -> Self:
        """Create a fake API serving only a project with the given tasks.

        ``other_projects`` are additional entries for ``list_projects`` that own
        no tasks. A single-project fake cannot tell a lookup that selects the
        right project from one that selects any project at all.
        """
        fixtures = LoadedFixtures(
            project=ProjectInfo(id=1, name=project_name),
            tasks=tasks,
            labels=[],
            task_data={},
        )
        fake = cls(fixtures)
        fake.other_projects = list(other_projects)
        return fake

    def _raise_if_failing(self, method: str, task_id: int) -> None:
        with self._lock:
            self.call_counts[method] += 1
        if task_id in self.no_data_task_ids and method != "get_task_jobs":
            raise TaskDataNotUploadedError("В задаче CVAT ещё нет загруженных данных", status_code=400)
        if task_id in self._fail_task_ids and method in self._fail_methods:
            raise CvatApiError("fake failure", status_code=self._fail_status)

    def _enter(self, method: str) -> None:
        """Count the call and fail it while *method* still owes failures."""
        with self._lock:
            self.call_counts[method] += 1
            remaining = self._flaky.get(method, 0)
            if remaining <= 0:
                return
            self._flaky[method] = remaining - 1
        raise CvatApiError(
            f"fake {method} failure",
            status_code=self._flaky_status,
            retry_after=self._flaky_retry_after,
        )

    # ------------------------------------------------------------------
    # Read port
    # ------------------------------------------------------------------

    def list_organizations(self) -> list[OrganizationInfo]:
        """Return organizations configured on the fake (empty by default)."""
        return list(self.organizations)

    def set_organization(self, org: str | None) -> None:
        """Record the org switch; ``None`` sends an empty header, as the SDK adapter does."""
        self.organization = org
        self.organization_header = "" if org is None else org
        self.organization_calls.append(org)

    def list_projects(self) -> list[ProjectInfo]:
        """Return the fixture project, the extras and the organization projects the current context lists."""
        self._enter("list_projects")
        header = self.organization_header
        owned = [
            project
            for slug, projects in self.organization_projects.items()
            if header is None or header == slug
            for project in projects
        ]
        return [self._project, *self.other_projects, *owned]

    def get_project(self, project_id: int) -> ProjectInfo:
        """Return one project by id from the fixture project and the extras."""
        self._enter("get_project")
        for project in (self._project, *self.other_projects):
            if project.id == project_id:
                return project
        raise CvatApiError(f"Project not found: {project_id}", status_code=404)

    def get_project_tasks(self, project_id: int) -> list[TaskInfo]:
        """Return the fixture project's tasks, or nothing for another project.

        CVAT scopes this endpoint to the project, so a fake that answered
        with its tasks whatever it was asked could not tell a caller that
        passes the right project id from one that passes any id at all.
        """
        self._enter("get_project_tasks")
        if project_id != self._project.id:
            return []
        return list(self._tasks)

    def get_task(self, task_id: int) -> TaskInfo:
        """Return one task by id, filling ``project_id`` from the fixture project."""
        self._enter("get_task")
        for task in self._tasks:
            if task.id == task_id:
                if task.project_id is not None:
                    return task
                return task.model_copy(update={"project_id": self._project.id})
        raise CvatApiError(f"Task not found: {task_id}", status_code=404)

    def get_project_labels(self, _project_id: int) -> list[LabelInfo]:
        """Return labels from fixture data."""
        return list(self._labels)

    def get_project_cloud_storage(self, _project_id: int) -> CloudStorageInfo | None:
        """Return the configured cloud storage (None unless one was given)."""
        return self._cloud_storage

    def get_task_data_meta(self, task_id: int) -> RawDataMeta:
        """Return frame metadata for a task by id."""
        self._raise_if_failing("get_task_data_meta", task_id)
        data_meta, _annotations = self._task_data[task_id]
        return data_meta

    def get_task_annotations(self, task_id: int) -> RawAnnotations:
        """Return shapes for a task by id."""
        self.annotation_calls.append(task_id)
        self._raise_if_failing("get_task_annotations", task_id)
        _data_meta, annotations = self._task_data[task_id]
        return annotations

    def get_task_issues(self, task_id: int) -> list[RawIssue]:
        """Return issues for a task by id (empty when not configured)."""
        self._raise_if_failing("get_task_issues", task_id)
        return list(self._issues.get(task_id, []))

    def get_task_labels(self, _task_id: int) -> list[LabelInfo]:
        """Return the project labels (fixtures share labels across tasks)."""
        return list(self._labels)

    def get_task_jobs(self, task_id: int) -> list[RawJob]:
        """Return the task's jobs: ``self.jobs`` when set, else one job over all frames.

        The default job's ``(stage, state)`` is whichever pair CVAT would
        have turned into the task's seeded status, so a fixture that asks
        for a completed task gets jobs that read as completed. Its id is
        the task id and its ``updated_date`` the task's.
        """
        self._raise_if_failing("get_task_jobs", task_id)
        return list(self._jobs_of(task_id))

    def _jobs_of(self, task_id: int) -> list[RawJob]:
        from cveta2.application.ports.dtos import RawJob

        if task_id in self.no_data_task_ids:
            return []
        if task_id in self.jobs:
            return self.jobs[task_id]
        data_meta, _annotations = self._task_data[task_id]
        task = next((t for t in self._tasks if t.id == task_id), None)
        stage, state = job_position_for_status(task.status if task else "")
        return [
            RawJob(
                id=task_id,
                start_frame=0,
                stop_frame=len(data_meta.frames),
                stage=stage,
                state=state,
                updated_date=task.updated_date if task else "",
            )
        ]

    def get_job_annotations(self, job_id: int) -> RawAnnotations:
        """Return the shapes of the task's annotations that fall in the job's frame range."""
        for task_id in self._task_data:
            for job in self._jobs_of(task_id):
                if job.id != job_id:
                    continue
                self.job_annotation_calls.append(job_id)
                self._raise_if_failing("get_job_annotations", task_id)
                _data_meta, annotations = self._task_data[task_id]
                return RawAnnotations(
                    shapes=[s for s in annotations.shapes if job.start_frame <= s.frame <= job.stop_frame],
                )
        raise CvatApiError(f"Job not found: {job_id}", status_code=404)

    def get_task_size(self, task_id: int) -> int:
        """Return the number of frames in a task.

        A task that is not here answers 404, as CVAT does: ``upload
        --resume`` reads a task id out of its manifest and has to survive
        that task having been deleted in the UI meanwhile.
        """
        if task_id not in self._task_data:
            raise CvatApiError(f"Task not found: {task_id}", status_code=404)
        data_meta, _annotations = self._task_data[task_id]
        return len(data_meta.frames)

    # ------------------------------------------------------------------
    # Write port (records traffic; keeps the task store consistent)
    # ------------------------------------------------------------------

    def create_task(self, spec: UploadTaskSpec) -> int:
        """Allocate a task id and register an empty task."""
        self._enter("create_task")
        with self._lock:
            self.writes.created_tasks.append(spec)
            task_id = max((t.id for t in self._tasks), default=0) + 1
            self._task_data[task_id] = (RawDataMeta(frames=[]), RawAnnotations())
            self._tasks.append(
                TaskInfo(
                    id=task_id,
                    name=spec.name,
                    project_id=spec.project_id,
                    status="annotation",
                    subset="",
                    updated_date="",
                )
            )
        return task_id

    def attach_task_data(self, task_id: int, spec: UploadTaskSpec) -> None:
        """Synthesize frame metadata for *task_id* from the spec."""
        self._enter("attach_task_data")
        data_meta = RawDataMeta(frames=[RawFrame(name=f, width=640, height=480) for f in spec.server_files])
        with self._lock:
            _, annotations = self._task_data[task_id]
            self._task_data[task_id] = (data_meta, annotations)

    def put_task_shapes(self, task_id: int, shapes: list[NewShape]) -> None:
        """Record uploaded shapes and make them readable back off the task.

        CVAT's action here is CREATE, so the shapes join whatever the task
        already had. Reflecting that in the store is what lets a test tell
        an upload that ran once from one that ran twice — the distinction
        ``upload --resume`` exists to preserve.
        """
        self._enter("put_task_shapes")
        with self._lock:
            self.writes.shapes.setdefault(task_id, []).extend(shapes)
            data_meta, annotations = self._task_data[task_id]
            next_id = len(annotations.shapes)
            self._task_data[task_id] = (
                data_meta,
                dataclasses.replace(
                    annotations,
                    shapes=[
                        *annotations.shapes,
                        *(_as_raw_shape(next_id + offset, shape) for offset, shape in enumerate(shapes)),
                    ],
                ),
            )

    def create_issue(self, issue: NewIssue) -> None:
        """Record a created issue and make it readable back off the task.

        ``get_task_jobs`` hands out one job per task keyed by the task id,
        so the issue's ``job_id`` is the task it belongs to. Reflecting the
        write is what lets a test tell one upload from two — the very thing
        ``upload --resume`` reads the issues back to check.
        """
        self._enter("create_issue")
        with self._lock:
            self.writes.issues.append(issue)
            stored = self._issues.setdefault(issue.job_id, [])
            self._issues[issue.job_id] = [
                *stored,
                RawIssue(
                    id=len(stored),
                    frame=issue.frame,
                    resolved=False,
                    comments=[issue.message],
                    position=list(issue.position),
                ),
            ]

    def set_deleted_frames(self, task_id: int, frame_ids: list[int]) -> None:
        """Record deleted frames and update the stored ``data_meta``."""
        self._enter("set_deleted_frames")
        with self._lock:
            self.writes.deleted_frames[task_id] = list(frame_ids)
            data_meta, annotations = self._task_data[task_id]
            self._task_data[task_id] = (
                dataclasses.replace(data_meta, deleted_frames=list(frame_ids)),
                annotations,
            )

    def delete_shapes(self, task_id: int, shapes: list[RawShape]) -> None:
        """Record deleted shapes per task."""
        self._enter("delete_shapes")
        with self._lock:
            self.writes.deleted_shapes.setdefault(task_id, []).extend(shapes)

    def delete_task(self, task_id: int) -> None:
        """Record the deletion and drop the task from the store."""
        self.writes.deleted_tasks.append(task_id)
        self._tasks = [t for t in self._tasks if t.id != task_id]
        self._task_data.pop(task_id, None)

    def update_job(
        self,
        job_id: int,
        *,
        stage: str | None = None,
        state: str | None = None,
    ) -> None:
        """Record a job stage/state update."""
        self.writes.job_updates.append((job_id, stage, state))

    def patch_project_labels(
        self,
        project_id: int,
        patches: list[LabelPatch],
    ) -> None:
        """Record label patches per project."""
        self.writes.label_patches.setdefault(project_id, []).extend(patches)
