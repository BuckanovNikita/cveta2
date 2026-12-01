"""Incrementally refresh source inventories and select only necessary annotation transfers."""

from collections import defaultdict
from dataclasses import dataclass, field

import pandas as pd

from cveta2.application.ports.managed_progress import Phase
from cveta2.application.ports.managed_sources import ManagedSourceReader
from cveta2.application.use_cases.managed_fetch import extended_tables
from cveta2.domain.bundle.splits import published_splits
from cveta2.domain.managed.merge import (
    CandidateRows,
    FetchOptions,
    ManagedFetch,
    SourceTables,
    concatenate,
    frame_evidence,
    partition_source,
    ranked_candidates,
)
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition
from cveta2.domain.managed.snapshot import (
    ExtendedTables,
    FetchSnapshot,
    FrameEvidence,
    ImageCandidate,
    ObservedObject,
    ObservedProject,
    ObservedSource,
)
from cveta2.domain.managed.update import FrameKey, StoredTaskRows, frame_keys
from cveta2.domain.verification.cells import nonnegative_id


@dataclass
class UpdateInputs:
    """Current definition and reviewed annotations alongside the previous source evidence."""

    definition: ManagedDefinition
    previous: ManagedFetch
    expected_parent: str | None
    observed_at: str
    options: FetchOptions


@dataclass
class _SourceUpdate:
    source: ObservedSource
    tables: SourceTables
    missing: set[tuple[str, int | None]] = field(default_factory=set)


def _same_object(before: ObservedSource | None, now: ObservedObject) -> bool:
    if not isinstance(before, ObservedObject):
        return False
    if now.version_id:
        return now.version_id == before.version_id and (not now.etag or now.etag == before.etag)
    return bool(now.etag) and now.etag == before.etag and not before.version_id


def _same_policy(previous: ObservedSource | None, source: ObservedProject) -> bool:
    return isinstance(previous, ObservedProject) and (previous.host, previous.organization, previous.labels_digest) == (
        source.host,
        source.organization,
        source.labels_digest,
    )


@dataclass
class _ProjectRefresh:
    """A project refresh retains each read so a fallback can reuse it."""

    source: ObservedProject
    index: int
    options: FetchOptions
    reader: ManagedSourceReader
    phase: Phase
    parts: dict[int, pd.DataFrame] = field(default_factory=dict)
    missing: dict[FrameKey, FrameEvidence] = field(default_factory=dict)

    transfers: int = 0

    def read(self, task_id: int, reason: str) -> None:
        """Replace one task's contribution with its verified live bytes."""
        with self.phase(f"CVAT {self.source.project_id} · задача {task_id} · {reason}"):
            self.transfers += 1
            source, frame = self.reader.read(self.source, task_id)
            if not isinstance(source, ObservedProject):
                raise ManagedDatasetError("A task read returned a different source type")
            states = [
                task.model_copy(update={"frames": frame_evidence(frame)}) if task.task_id == task_id else task
                for task in source.tasks
            ]
            self.source = source.model_copy(update={"tasks": states})
            self.parts[task_id] = frame
            self.missing = {key: value for key, value in self.missing.items() if key[0] != task_id}

    def prepare(self, previous: ObservedSource | None, stored: StoredTaskRows) -> None:
        """Restore unchanged task evidence and fetch new or invalidated task inputs."""
        old = (
            {task.task_id: task for task in previous.tasks}
            if isinstance(previous, ObservedProject) and _same_policy(previous, self.source)
            else {}
        )
        for task in self.source.tasks:
            if task.outcome != "read":
                continue
            before = old.get(task.task_id)
            if (
                before is None
                or before.frames is None
                or before.model_dump(exclude={"frames"}) != task.model_dump(exclude={"frames"})
            ):
                self.read(task.task_id, "изменился источник")
            else:
                with self.phase(f"CVAT задача {task.task_id} · повторное использование снимка"):
                    rows, missing = stored.reconstruct(before)
                    self.parts[task.task_id] = rows
                    self.missing.update(missing)
                    self.source = self.source.model_copy(
                        update={
                            "tasks": [before if item.task_id == task.task_id else item for item in self.source.tasks]
                        }
                    )

    def partition(self) -> _SourceUpdate:
        """Repartition the project and materialize incomplete groups needed by archives."""
        group = self._partition()
        required = {key[0] for frame in group.extended.values() for key in frame_keys(frame) if key in self.missing}
        for task_id in sorted(required):
            self.read(task_id, "восстановление исходных строк extended")
        if required:
            group = self._partition()
        missing = set()
        for candidate in group.candidates:
            item = candidate.evidence
            evidence = self.missing.get((item.task_id or 0, item.image_name, item.outcome != "live"))
            if evidence:
                candidate.evidence = item.model_copy(update={"digest": evidence.digest})
                missing.add((item.image_name, item.task_id))
        return _SourceUpdate(self.source, group, missing)

    def _partition(self) -> SourceTables:
        rows = concatenate(list(self.parts.values()))
        return partition_source(self.source, rows, self.index, raw=self.options.raw, save_tasks=self.options.save_tasks)


class IncrementalFetch:
    """Refresh one dataset generation and apply existing manual image edits."""

    def __init__(self, inputs: UpdateInputs, reader: ManagedSourceReader, phase: Phase) -> None:
        """Keep source observations, transferred task bodies and prior winner identities together."""
        self.inputs, self.reader, self.phase = inputs, reader, phase
        self.prior = {source.identity: source for source in inputs.previous.snapshot.sources}
        self.previous_images = {c.image_name: c for c in inputs.previous.snapshot.candidates if c.winner}
        self.updates: list[_SourceUpdate] = []
        self.projects: dict[int, _ProjectRefresh] = {}
        self.stored = StoredTaskRows()
        self.object_transfers = 0
        for table in inputs.previous.tables.values():
            self.stored.index(table)
        self.stored.index(inputs.previous.rows)

    def _object(self, source: ObservedObject, index: int, *, force: bool) -> _SourceUpdate:
        if not force and _same_object(self.prior.get(source.identity), source):
            candidates = [
                item.model_copy(update={"source_index": index})
                for item in self.inputs.previous.snapshot.candidates
                if self.inputs.previous.snapshot.sources[item.source_index].identity == source.identity
            ]
            with self.phase(f"S3 {source.uri} · повторное использование снимка"):
                return _SourceUpdate(
                    source,
                    SourceTables([CandidateRows(item, pd.DataFrame()) for item in candidates], {}),
                    {(item.image_name, item.task_id) for item in candidates},
                )
        with self.phase(f"S3 GET {source.uri} · {'резервная аннотация' if force else 'изменился объект'}"):
            self.object_transfers += 1
            observed, rows = self.reader.read(source)
            return _SourceUpdate(observed, partition_source(observed, rows, index, raw=False, save_tasks=False))

    def _reuse_project(self, previous: ObservedSource | None, project: _ProjectRefresh) -> _SourceUpdate | None:
        before = self.inputs.previous
        source = project.source
        if not isinstance(previous, ObservedProject):
            return None
        exclude = {"tasks": {"__all__": {"frames"}}}
        if source.model_dump(exclude=exclude) != previous.model_dump(exclude=exclude):
            return None
        selection = before.snapshot.extended
        if (project.options.raw and not selection.raw) or (project.options.save_tasks and not selection.save_tasks):
            return None
        project.source = previous
        task_ids = {str(task.task_id) for task in previous.tasks}
        tables = {}
        for path, table in before.tables.items():
            if ("/.tasks/" in path and not project.options.save_tasks) or (
                path == "extended/raw.csv.tar.gz" and not project.options.raw
            ):
                continue
            if "/.tasks/" in path and path.rsplit("task_", 1)[1].split(".", 1)[0] not in task_ids:
                continue
            tables[path] = table.loc[table.task_id.map(lambda value: str(nonnegative_id(value))).isin(task_ids)]
        items = [
            item.model_copy(update={"source_index": project.index})
            for item in before.snapshot.candidates
            if before.snapshot.sources[item.source_index].identity == previous.identity
        ]
        candidates = []
        missing = set()
        indexed_frames = {
            (task.task_id, frame.image_name, frame.deleted): frame
            for task in previous.tasks
            for frame in task.frames or []
        }
        for item in items:
            key = item.task_id or 0, item.image_name, item.outcome != "live"
            evidence = indexed_frames.get(key)
            rows = (
                self.stored.groups.get((key, evidence.source_digest)) if evidence and evidence.source_digest else None
            )
            if rows is None:
                rows = pd.DataFrame()
                missing.add((item.image_name, item.task_id))
            candidates.append(CandidateRows(item, rows))
        return _SourceUpdate(previous, SourceTables(candidates, tables), missing)

    def _observe(self) -> None:
        for index, selector in enumerate(self.inputs.definition.sources):
            with self.phase(f"Инвентаризация {selector.type} {selector.identity[1]}"):
                source = self.reader.inspect(selector)
            if isinstance(source, ObservedObject):
                self.updates.append(self._object(source, index, force=False))
            else:
                project = _ProjectRefresh(source, index, self.inputs.options, self.reader, self.phase)
                previous = self.prior.get(source.identity)
                self.projects[index] = project
                reused = self._reuse_project(previous, project)
                if reused is None:
                    project.prepare(previous, self.stored)
                    reused = project.partition()
                self.updates.append(reused)

    def _unchanged(self, candidate: ImageCandidate) -> bool:
        prior = self.previous_images.get(candidate.image_name)
        if prior is None:
            return False
        return (
            prior.outcome,
            prior.task_id,
            prior.digest,
            self.inputs.previous.snapshot.sources[prior.source_index].identity,
        ) == (
            candidate.outcome,
            candidate.task_id,
            candidate.digest,
            self.updates[candidate.source_index].source.identity,
        )

    def _winners(self) -> tuple[dict[str, CandidateRows], list[ImageCandidate]]:
        return ranked_candidates([update.tables for update in self.updates], [update.source for update in self.updates])

    def _fallbacks(self, winners: dict[str, CandidateRows]) -> None:
        reads: dict[int, set[int | None]] = defaultdict(set)
        for candidate in winners.values():
            item = candidate.evidence
            if (
                item.outcome == "live"
                and not self._unchanged(item)
                and (item.image_name, item.task_id) in self.updates[item.source_index].missing
            ):
                reads[item.source_index].add(item.task_id)
        for index, tasks in reads.items():
            source = self.updates[index].source
            if isinstance(source, ObservedObject):
                self.updates[index] = self._object(source, index, force=True)
            else:
                project = self.projects[index]
                if not project.parts:
                    project.prepare(self.prior.get(source.identity), self.stored)
                for task in tasks:
                    if task is not None:
                        project.read(task, "резервная аннотация")
                self.updates[index] = project.partition()

    def run(self) -> ManagedFetch:
        """Resolve selected fallbacks and preserve review rows when the effective source is unchanged."""
        self._observe()
        winners, _ = self._winners()
        self._fallbacks(winners)
        winners, evidence = self._winners()
        reviewed = self.inputs.previous.rows
        splits = published_splits(reviewed)
        keep = {
            name
            for name, candidate in winners.items()
            if candidate.evidence.outcome == "live" and self._unchanged(candidate.evidence)
        }
        frames = [reviewed.loc[reviewed["image_name"].isin(keep)]]
        for name, candidate in winners.items():
            if name in keep or candidate.evidence.outcome != "live":
                continue
            frames.append(candidate.rows.assign(split=splits.get(name, "")))
        tables = extended_tables([u.tables for u in self.updates], raw=self.inputs.options.raw)
        snapshot = FetchSnapshot(
            format="cveta2-managed-snapshot",
            schema_version=1,
            observed_at=self.inputs.observed_at,
            expected_parent=self.inputs.expected_parent,
            sources=[u.source for u in self.updates],
            candidates=evidence,
            extended=ExtendedTables(
                raw=self.inputs.options.raw, save_tasks=self.inputs.options.save_tasks, archives=list(tables)
            ),
        )
        transfers = self.object_transfers + sum(project.transfers for project in self.projects.values())
        skipped = sum(task.outcome != "read" for project in self.projects.values() for task in project.source.tasks)
        units = sum(len(source.tasks) if isinstance(source, ObservedProject) else 1 for source in snapshot.sources)
        with self.phase(
            f"Получено: {transfers} · использовано из снимка: {units - skipped - transfers} · пропущено: {skipped}"
        ):
            return ManagedFetch(concatenate(frames), snapshot, tables)
