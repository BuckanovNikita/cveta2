"""Portable fetch-time inventory, annotation candidates and whole-image winners."""

from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from cveta2.domain.configuration.models import CvatIdentity
from cveta2.domain.managed.metadata import (
    CvatProjectSource,
    ManagedRecord,
    S3CsvSource,
    SchemaVersion,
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


class FrameEvidence(ManagedRecord):
    """Identity of one source image's live rows or deletion within a task."""

    image_name: Nonempty
    deleted: bool
    completed: bool
    width: int
    height: int
    digest: Nonempty
    source_digest: Nonempty | None = None


class ObservedTask(ManagedRecord):
    """Membership and read outcome, including tasks that supplied no rows."""

    task_id: Identifier
    status: Nonempty
    updated_at: Timestamp
    outcome: Literal["read", "ignored", "no-data"]
    jobs: list[ObservedJob]
    frames: list[FrameEvidence] | None = None


class ObservedProject(CvatProjectSource, CvatIdentity):
    """Effective project policy and the state read from its CVAT server."""

    labels_digest: Nonempty
    ignored_task_ids: list[Identifier]
    tasks: list[ObservedTask]

    @model_validator(mode="after")
    def ignored_tasks(self) -> Self:
        """Check recorded task outcomes against effective ignore settings."""
        ignored = set(self.ignored_task_ids)
        if len(ignored) != len(self.ignored_task_ids):
            raise ValueError("Duplicate ignored task ID")
        for task in self.tasks:
            if (task.task_id in ignored) != (task.outcome == "ignored"):
                raise ValueError(f"Inconsistent ignored state for task {task.task_id}")
        return self


class ObservedObject(S3CsvSource):
    """Identity of the exact object bytes read, when supplied by the store."""

    version_id: Nonempty | None = None
    etag: Nonempty | None = None


type ObservedSource = Annotated[ObservedProject | ObservedObject, Field(discriminator="type")]


class ImageCandidate(ManagedRecord):
    """Source annotation identity for one image, without the annotation body."""

    image_name: Nonempty
    source_index: int = Field(ge=0)
    task_id: Identifier | None
    outcome: Literal["live", "deleted", "reopened"]
    digest: Nonempty
    winner: bool
    image_width: int | None = None
    image_height: int | None = None

    @property
    def precedence(self) -> tuple[int, int]:
        """Rank eligible task IDs first, breaking ties by declared source order."""
        return self.task_id or 0, -self.source_index


class ExtendedTables(ManagedRecord):
    """Fetch output selection and its actual archive paths."""

    raw: bool
    save_tasks: bool
    archives: list[str]


def _readable_tasks(sources: list[ObservedSource]) -> dict[tuple[int, int | None], set[tuple[str, bool]] | None]:
    """Check server-scoped task/job identities and index candidate-producing tasks."""
    task_ids: set[tuple[str, int]] = set()
    job_ids: set[tuple[str, int]] = set()
    readable: dict[tuple[int, int | None], set[tuple[str, bool]] | None] = {}
    for index, source in enumerate(sources):
        if not isinstance(source, ObservedProject):
            continue
        for task in source.tasks:
            identity = (source.host, task.task_id)
            if identity in task_ids:
                raise ValueError(f"Duplicate CVAT task ID {task.task_id}")
            task_ids.add(identity)
            if task.outcome == "read":
                readable[index, task.task_id] = (
                    {(frame.image_name, frame.deleted) for frame in task.frames if frame.completed}
                    if task.frames is not None
                    else None
                )
            for job in task.jobs:
                identity = (source.host, job.job_id)
                if identity in job_ids:
                    raise ValueError(f"Duplicate CVAT job ID {job.job_id}")
                job_ids.add(identity)
    return readable


class FetchSnapshot(ManagedRecord):
    """Versioned evidence of the inputs to one managed fetch."""

    format: Literal["cveta2-managed-snapshot"]
    schema_version: SchemaVersion
    observed_at: Timestamp
    expected_parent: Nonempty | None
    sources: list[ObservedSource] = Field(min_length=1)
    candidates: list[ImageCandidate]
    extended: ExtendedTables

    def same_source_history(self, other: Self) -> bool:
        """Compare evidence independently of the observation time or parent generation."""
        ignored = {"observed_at", "expected_parent"}
        return self.model_dump(exclude=ignored) == other.model_dump(exclude=ignored)

    @model_validator(mode="after")
    def consistent_inventory(self) -> Self:
        """Resolve every candidate against the inventory and check the recorded winner."""
        require_unique_sources(self.sources)
        readable = _readable_tasks(self.sources)
        by_image: dict[str, list[ImageCandidate]] = defaultdict(list)
        for candidate in self.candidates:
            index = candidate.source_index
            if index >= len(self.sources):
                raise ValueError(f"Unknown candidate source {index} for {candidate.image_name!r}")
            if isinstance(self.sources[index], ObservedProject):
                key = index, candidate.task_id
                if key not in readable:
                    raise ValueError(
                        f"Unknown or unread candidate task {candidate.task_id} for {candidate.image_name!r}"
                    )
                completed = readable[key]
                frame = candidate.image_name, candidate.outcome != "live"
                if completed is not None and frame not in completed:
                    raise ValueError(
                        f"Candidate {candidate.image_name!r} disagrees with recorded frame evidence "
                        f"of task {candidate.task_id}"
                    )
            by_image[candidate.image_name].append(candidate)
        for name, candidates in by_image.items():
            ranks = [candidate.precedence for candidate in candidates]
            if len(set(ranks)) != len(ranks):
                raise ValueError(f"Duplicate source/task candidate for {name!r}")
            winner = max(ranks)
            if any(candidate.winner != (candidate.precedence == winner) for candidate in candidates):
                raise ValueError(f"Recorded winner disagrees with candidate precedence for {name!r}")
        return self
