"""Refresh a managed dataset from a task inventory and reviewed annotations."""

from dataclasses import dataclass
from functools import cached_property

import pandas as pd

from cveta2.application.ports.managed_progress import Phase
from cveta2.application.ports.managed_sources import ManagedSourceReader
from cveta2.application.use_cases.managed_fetch import extended_tables, fetch_source
from cveta2.domain.class_registry import registry_differences
from cveta2.domain.managed.merge import (
    FetchOptions,
    ManagedFetch,
    SourceTables,
    concatenate,
    partition_source,
    ranked_candidates,
)
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition
from cveta2.domain.managed.snapshot import (
    REGISTRY_SNAPSHOT_VERSION,
    ExtendedTables,
    FetchSnapshot,
    ObservedObject,
    ObservedProject,
    ObservedSource,
)
from cveta2.domain.managed.update import ReviewBaseline, same_object
from cveta2.domain.models import Split
from cveta2.domain.verification.cells import explicitly_true, is_missing, nonnegative_id


@dataclass
class UpdateInputs:
    """Current definition and reviewed annotations alongside the previous inventory."""

    definition: ManagedDefinition
    previous: ManagedFetch
    expected_parent: str | None
    observed_at: str
    options: FetchOptions
    known_splits: dict[str, Split]


class IncrementalFetch:
    """Reuse an unchanged generation and replay sources when their ownership can change."""

    def __init__(self, inputs: UpdateInputs, reader: ManagedSourceReader, phase: Phase) -> None:
        """Bind the source reader and task inventory for one update."""
        self.inputs, self.reader, self.phase = inputs, reader, phase
        self.before = inputs.previous.snapshot.inventory()
        self.prior = {source.identity: source for source in self.before.sources}

    @cached_property
    def _raw_tasks(self) -> dict[int, pd.DataFrame]:
        raw = self.inputs.previous.tables["extended/raw.csv.tar.gz"]
        return {int(str(key)): group for key, group in raw.groupby(raw.task_id.map(nonnegative_id), sort=False)}

    def _read(self, source: ObservedSource) -> tuple[ObservedSource, pd.DataFrame]:
        raw = self.inputs.previous.tables.get("extended/raw.csv.tar.gz")
        old = self.prior.get(source.identity)
        if raw is None or not isinstance(source, ObservedProject) or not isinstance(old, ObservedProject):
            return fetch_source(self.reader, source, self.phase)
        if (old.host, old.organization) != (source.host, source.organization):
            return fetch_source(self.reader, source, self.phase)
        archived = {task.task_id: task for task in old.tasks}
        parts = []
        for task in source.tasks:
            if task.outcome != "read":
                continue
            if archived.get(task.task_id) == task:
                rows = self._raw_tasks.get(task.task_id, raw.iloc[:0]).copy()
                rows["task_completed"] = [None if is_missing(v) else explicitly_true(v) for v in rows.task_completed]
            else:
                with self.phase(f"Чтение проекта {source.project_id}, задача {task.task_id}"):
                    _, rows = self.reader.read(source, task.task_id)
            parts.append(rows)
        return source, concatenate(parts)

    def _historical_csvs(self, changed: set[int]) -> dict[int, SourceTables]:
        """Recover previous CSV ownership when S3 can serve the pinned revision."""
        history = {}
        for index in sorted(changed):
            old = self.before.sources[index]
            if not isinstance(old, ObservedObject) or not old.version_id:
                continue
            with self.phase(f"Чтение предыдущей версии CSV {old.uri}"):
                try:
                    _, rows = self.reader.read(old)
                except ManagedDatasetError:
                    # An expired version cannot establish ownership of a taskless row.
                    continue
                history[index] = partition_source(old, rows, index, raw=False, save_tasks=False)
        return history

    def _result(
        self, sources: list[ObservedSource], rows: pd.DataFrame, tables: dict[str, pd.DataFrame]
    ) -> ManagedFetch:
        options = self.inputs.options
        with self.phase("Чтение реестра классов"):
            records = self.reader.fetch_registry(self.inputs.definition.api_url)
        changes = registry_differences(self.before.classes, records)
        stage = "Снимок источников" + (" · " + "\n".join(changes) if changes else "")
        with self.phase(stage):
            snapshot = FetchSnapshot(
                format="cveta2-managed-snapshot",
                schema_version=REGISTRY_SNAPSHOT_VERSION,
                classes=records,
                observed_at=self.inputs.observed_at,
                expected_parent=self.inputs.expected_parent,
                sources=sources,
                extended=ExtendedTables(raw=options.raw, save_tasks=options.save_tasks, archives=list(tables)),
            )
        return ManagedFetch(rows, snapshot, tables)

    def run(self) -> ManagedFetch:
        """Keep reviewed rows of the winning task, including a reviewer's deliberate removal."""
        sources = []
        for selector in self.inputs.definition.sources:
            with self.phase(f"Инвентаризация {selector.type} {selector.identity[1]}"):
                sources.append(self.reader.inspect(selector))
        before = self.inputs.previous
        options = self.inputs.options
        if (
            sources == self.before.sources
            and all(not isinstance(s, ObservedObject) or same_object(self.prior.get(s.identity), s) for s in sources)
            and (not options.raw or self.before.extended.raw)
            and (not options.save_tasks or self.before.extended.save_tasks)
        ):
            tables = {
                path: table
                for path, table in before.tables.items()
                if (options.raw or path != "extended/raw.csv.tar.gz") and (options.save_tasks or "/.tasks/" not in path)
            }
            return self._result(sources, before.rows, tables)

        groups = []
        for i, source in enumerate(sources):
            observed, frame = self._read(source)
            sources[i] = observed
            groups.append(partition_source(observed, frame, i, raw=options.raw, save_tasks=options.save_tasks))
        winners = ranked_candidates(groups, sources)
        current = {source.identity: source for source in sources}
        unavailable = (
            {
                i
                for i, old in enumerate(self.before.sources)
                if isinstance(old, ObservedObject) and not same_object(current.get(old.identity), old)
            }
            if not before.snapshot.has_image_history
            else set()
        )
        history = self._historical_csvs(unavailable)
        unavailable.difference_update(history)
        baseline = ReviewBaseline.recover(
            before.snapshot,
            list(zip(sources, groups, strict=True)),
            (before.tables["extended/raw.csv.tar.gz"],) if before.snapshot.extended.raw else before.tables.values(),
            history,
            unavailable,
        )
        reviewed_ids = {
            name: {nonnegative_id(value) or 0 for value in group.task_id}
            for name, group in before.rows.reindex(columns=["image_name", "task_id"]).groupby("image_name", sort=False)
        }
        keep = set()
        fresh = []
        for name, winner in winners.items():
            if winner.outcome != "live":
                continue
            if baseline.retain(winner, sources[winner.source_index], reviewed_ids.get(name)):
                keep.add(name)
            else:
                fresh.append(winner.rows.assign(split=self.inputs.known_splits.get(name, "")))
        rows = concatenate([before.rows.loc[before.rows.image_name.isin(keep)], *fresh])
        return self._result(sources, rows, extended_tables(groups, raw=options.raw))
