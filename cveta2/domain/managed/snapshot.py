"""Portable fetch-time inventory: fetch metadata and the tasks and jobs each CVAT project held."""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, field_validator, model_validator

from cveta2.domain.configuration.models import CvatIdentity
from cveta2.domain.managed.metadata import (
    CvatProjectSource,
    ManagedRecord,
    S3CsvSource,
    require_unique_sources,
)


def _timestamp(value: object) -> str:
    """Retain ISO text and accept the native timestamp produced by safe YAML."""
    if isinstance(value, datetime):
        return value.isoformat()
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Expected an ISO timestamp")
    datetime.fromisoformat(value)
    return value


SNAPSHOT_VERSION = 4

type Timestamp = Annotated[str, BeforeValidator(_timestamp)]
type Identifier = Annotated[int, Field(gt=0)]
type Nonempty = Annotated[str, Field(min_length=1)]


class ObservedJob(ManagedRecord):
    """Review state and frame range of one observable job."""

    job_id: Identifier
    type: Nonempty
    start_frame: int = Field(ge=0)
    stop_frame: int = Field(ge=0)
    stage: Nonempty
    state: Nonempty
    updated_at: Timestamp

    @model_validator(mode="after")
    def valid_frame_range(self) -> Self:
        """Reject a reversed interval."""
        if self.stop_frame < self.start_frame:
            raise ValueError(f"Invalid frame range for job {self.job_id}")
        return self


def regular_job_statuses(jobs: list[ObservedJob]) -> dict[int, tuple[str, str]]:
    """Index the observed workflow positions of regular annotation jobs."""
    return {job.job_id: (job.stage, job.state) for job in jobs if job.type == "annotation"}


_STAGE_ORDER = {"annotation": 0, "validation": 1, "acceptance": 2}
_STATE_ORDER = {"new": 0, "rejected": 0, "in progress": 1, "completed": 2}


def _position_rank(position: tuple[str, str]) -> tuple[int, int]:
    stage, state = position
    return _STAGE_ORDER.get(stage, -1), _STATE_ORDER.get(state, -1)


class ObservedTask(ManagedRecord):
    """Membership and read outcome, including tasks that supplied no rows."""

    task_id: Identifier
    status: Nonempty
    updated_at: Timestamp
    outcome: Literal["read", "ignored", "no-data"]
    jobs: list[ObservedJob]

    @property
    def regular_job_statuses(self) -> dict[int, tuple[str, str]]:
        """Index participating jobs by their stable CVAT IDs."""
        return regular_job_statuses(self.jobs)

    @property
    def minimum_status(self) -> tuple[str, str] | None:
        """Return the least advanced regular job position observed in this task."""
        return min(self.regular_job_statuses.values(), key=_position_rank, default=None)

    @property
    def eligible(self) -> bool:
        """Check whether this readable task has finished regular annotation review."""
        return self.outcome == "read" and self.minimum_status == ("acceptance", "completed")


class ProjectObservation(CvatProjectSource, CvatIdentity):
    """The CVAT server of a project source and its effective ignore settings."""

    ignored_task_ids: list[Identifier]

    @field_validator("ignored_task_ids")
    @staticmethod
    def distinct_ignored_tasks(value: list[int]) -> list[int]:
        """Name each ignored task once."""
        if len(set(value)) != len(value):
            raise ValueError("Duplicate ignored task ID")
        return value


class ObservedProject(ProjectObservation):
    """Effective project policy and the state read from its CVAT server."""

    tasks: list[ObservedTask]

    @model_validator(mode="after")
    def ignored_tasks(self) -> Self:
        """Check recorded task outcomes against effective ignore settings."""
        ignored = set(self.ignored_task_ids)
        for task in self.tasks:
            if (task.task_id in ignored) != (task.outcome == "ignored"):
                raise ValueError(f"Inconsistent ignored state for task {task.task_id}")
        return self


class ObservedObject(S3CsvSource):
    """Identity of the exact object bytes read, when supplied by the store."""

    version_id: Nonempty | None = None
    etag: Nonempty | None = None


type ObservedSource = Annotated[ObservedProject | ObservedObject, Field(discriminator="type")]
type SourceObservation = Annotated[ProjectObservation | ObservedObject, Field(discriminator="type")]


class ExtendedTables(ManagedRecord):
    """Fetch output selection and its actual archive paths."""

    raw: bool
    save_tasks: bool
    archives: list[str]


def _check_identities(sources: list[ObservedSource]) -> None:
    """Require each task and job ID to appear once on its CVAT server."""
    task_ids: set[tuple[str, int]] = set()
    job_ids: set[tuple[str, int]] = set()
    for source in sources:
        if not isinstance(source, ObservedProject):
            continue
        for task in source.tasks:
            identity = (source.host, task.task_id)
            if identity in task_ids:
                raise ValueError(f"Duplicate CVAT task ID {task.task_id}")
            task_ids.add(identity)
            for job in task.jobs:
                identity = (source.host, job.job_id)
                if identity in job_ids:
                    raise ValueError(f"Duplicate CVAT job ID {job.job_id}")
                job_ids.add(identity)


class FetchMetadata(ManagedRecord):
    """The content of ``snapshot.yaml``: what one fetch observed, apart from its tasks and classes."""

    format: Literal["cveta2-managed-snapshot"]
    schema_version: Annotated[int, Field(ge=SNAPSHOT_VERSION, le=SNAPSHOT_VERSION)]
    observed_at: Timestamp
    expected_parent: Nonempty | None
    sources: list[SourceObservation] = Field(min_length=1)
    extended: ExtendedTables

    @field_validator("sources")
    @staticmethod
    def ordered_sources(value: list[SourceObservation]) -> list[SourceObservation]:
        """Reject a source observed at two positions."""
        require_unique_sources(value)
        return value


class FetchSnapshot(ManagedRecord):
    """Evidence of the inputs to one managed fetch: its metadata joined with its task inventory."""

    format: Literal["cveta2-managed-snapshot"]
    schema_version: Annotated[int, Field(ge=SNAPSHOT_VERSION, le=SNAPSHOT_VERSION)]
    observed_at: Timestamp
    expected_parent: Nonempty | None
    sources: list[ObservedSource] = Field(min_length=1)
    extended: ExtendedTables

    @classmethod
    def assemble(cls, metadata: FetchMetadata, tasks: Mapping[int, list[ObservedTask]]) -> Self:
        """Join the fetch metadata with the tasks observed in each of its CVAT projects."""
        data = metadata.model_dump(exclude_unset=True)
        for index, source in enumerate(data["sources"]):
            if index in tasks:
                source["tasks"] = tasks[index]
        return cls.model_validate(data)

    @property
    def metadata(self) -> FetchMetadata:
        """Leave the task observations to the task inventory."""
        data = self.model_dump(exclude_unset=True, exclude={"sources": {"__all__": {"tasks"}}})
        return FetchMetadata.model_validate(data)

    def same_source_history(self, other: Self) -> bool:
        """Compare evidence independently of the observation time or parent generation."""
        ignored = {"observed_at", "expected_parent"}
        return self.model_dump(exclude=ignored) == other.model_dump(exclude=ignored)

    @model_validator(mode="after")
    def consistent_inventory(self) -> Self:
        """Require distinct sources and server-scoped task and job identities."""
        require_unique_sources(self.sources)
        _check_identities(self.sources)
        return self
