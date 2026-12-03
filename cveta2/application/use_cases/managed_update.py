"""Refresh a managed dataset from a task inventory and reviewed annotations."""

from dataclasses import dataclass

import pandas as pd

from cveta2.application.ports.managed_progress import CountedPhase
from cveta2.application.ports.managed_sources import ManagedSourceReader
from cveta2.application.use_cases.managed_fetch import extended_tables, fetch_source, promote_sources
from cveta2.domain.managed.classes import rewrite_labels
from cveta2.domain.managed.merge import (
    DEFERRED_JOB_IDS,
    FetchOptions,
    ManagedFetch,
    SourceTables,
    concatenate,
    partition_source,
    ranked_candidates,
    source_archive,
    with_task_completion,
)
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition
from cveta2.domain.managed.registry import SavedClasses, registry_changes
from cveta2.domain.managed.snapshot import (
    SNAPSHOT_VERSION,
    ExtendedTables,
    FetchSnapshot,
    ObservedObject,
    ObservedProject,
    ObservedSource,
    ObservedTask,
)
from cveta2.domain.managed.update import PriorWinner, ReviewBaseline, legacy_eligible, same_object
from cveta2.domain.models import Split
from cveta2.domain.partition import completed_task_ids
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


def _same_annotation_inputs(old: ObservedSource, new: ObservedSource) -> bool:
    """Check which inventory changes can affect the reviewed rows or their partitions."""
    if isinstance(old, ObservedProject) and isinstance(new, ObservedProject):
        return (old.identity, old.host, old.organization) == (new.identity, new.host, new.organization) and {
            t.task_id: t.regular_job_statuses for t in old.tasks if t.outcome == "read"
        } == {t.task_id: t.regular_job_statuses for t in new.tasks if t.outcome == "read"}
    return isinstance(new, ObservedObject) and same_object(old, new)


def _requires_read(previous: ObservedTask | None, current: ObservedTask) -> bool:
    if previous is None or previous.outcome != "read":
        return True
    before, after = previous.regular_job_statuses, current.regular_job_statuses
    return any(before[key] != after[key] for key in before.keys() & after.keys())


def _surviving_rows(rows: pd.DataFrame, previous: ObservedTask, current: ObservedTask) -> pd.DataFrame:
    """Archive rows identify frames. Keep shared frames while an original regular job covers them."""
    before, after = previous.regular_job_statuses.keys(), current.regular_job_statuses.keys()
    if before == after or rows.empty:
        return rows
    # Membership can change over several generations before the next annotation read.
    # Every row of the archived task carries the same list of jobs still awaiting that read.
    deferred: set[int] = set()
    if DEFERRED_JOB_IDS in rows:
        cell = rows[DEFERRED_JOB_IDS].iloc[0]
        if not is_missing(cell):
            deferred = {int(key) for key in str(cell).split()}
    contributors = (before & after) - deferred
    frames = pd.to_numeric(rows.frame_id, errors="coerce")
    retained = pd.Series(data=False, index=rows.index)
    rows = rows.drop(columns=DEFERRED_JOB_IDS, errors="ignore")
    if unread := after - contributors:
        rows[DEFERRED_JOB_IDS] = " ".join(str(key) for key in sorted(unread))
    # Frame extraction prefers the lowest-ID unfinished regular job in an overlap.
    surviving = [job for job in current.jobs if job.job_id in contributors]
    for job in sorted(surviving, key=lambda job: ((job.stage, job.state) != ("acceptance", "completed"), -job.job_id)):
        covered = frames.between(job.start_frame, job.stop_frame)
        retained |= covered
        rows.loc[covered, ["job_stage", "job_state"]] = job.stage, job.state
    return rows.loc[retained]


class IncrementalFetch:
    """Reuse an unchanged generation and replay sources when their ownership can change."""

    def __init__(self, inputs: UpdateInputs, reader: ManagedSourceReader, phase: CountedPhase) -> None:
        """Bind the source reader and task inventory for one update."""
        self.inputs, self.reader, self.phase = inputs, reader, phase
        self.before = inputs.previous.snapshot
        self.prior = {source.identity: source for source in self.before.sources}

        self.originals = {
            source.identity: inputs.previous.tables[source_archive(i)]
            for i, source in enumerate(self.before.sources)
            if source_archive(i) in inputs.previous.tables
        }

    def _needs_repartition(self) -> bool:
        """Detect old archives where special or missing jobs changed the winning tasks."""
        for source in self.before.sources:
            if not isinstance(source, ObservedProject):
                continue
            ambiguous = {
                task.task_id: task.eligible
                for task in source.tasks
                if task.outcome == "read" and (not task.jobs or any(job.type != "annotation" for job in task.jobs))
            }
            if not ambiguous:
                continue
            rows = self.originals.get(source.identity, self.inputs.previous.tables.get("extended/raw.csv.tar.gz"))
            if rows is None:
                if any(
                    not task.jobs or legacy_eligible(task) != task.eligible
                    for task in source.tasks
                    if task.task_id in ambiguous
                ):
                    return True
                continue
            affected = rows.loc[rows.task_id.map(nonnegative_id).isin(ambiguous)].copy()
            affected["task_completed"] = [
                None if is_missing(value) else explicitly_true(value) for value in affected.task_completed
            ]
            completed = completed_task_ids(affected)
            if any((key in completed) != ambiguous[key] for key in affected.task_id.map(nonnegative_id).dropna()):
                return True
        return False

    def _kept(self, stage: str, count: int) -> None:
        """Report sources that keep their archived rows without a transfer."""
        if count:
            with self.phase(stage, count) as advance:
                for _ in range(count):
                    advance()

    def _archived_object(self, source: ObservedSource) -> pd.DataFrame | None:
        """Return the archived rows of an S3 object whose identity is unchanged."""
        if isinstance(source, ObservedObject) and same_object(self.prior.get(source.identity), source):
            return self.originals.get(source.identity)
        return None

    def _read_in_full(self, source: ObservedSource, old: ObservedSource | None) -> tuple[ObservedSource, pd.DataFrame]:
        """Name why the previous generation cannot supply this source's rows, then read it."""
        reason = "нет архива источника"
        if old is None:
            reason = "новый источник"
        elif isinstance(source, ObservedObject):
            if not (source.version_id or source.etag):
                reason = "S3 не сообщает версию и ETag"
            elif old != source:
                reason = "объект изменился"
        elif isinstance(old, ObservedProject) and (old.host, old.organization) != (source.host, source.organization):
            reason = "другой сервер или организация"
        return fetch_source(self.reader, source, self.phase, f" · {reason}")

    def _read(self, source: ObservedSource) -> tuple[ObservedSource, pd.DataFrame]:
        archived_object = self._archived_object(source)
        if archived_object is not None:
            return source, archived_object
        old = self.prior.get(source.identity)
        raw = self.originals.get(source.identity)
        if raw is None:
            raw = self.inputs.previous.tables.get("extended/raw.csv.tar.gz")
        if raw is None or not isinstance(source, ObservedProject) or not isinstance(old, ObservedProject):
            return self._read_in_full(source, old)
        if (old.host, old.organization) != (source.host, source.organization):
            return self._read_in_full(source, old)
        by_task = {int(str(key)): group for key, group in raw.groupby(raw.task_id.map(nonnegative_id), sort=False)}
        archived = {task.task_id: task for task in old.tasks}
        tasks = [task for task in source.tasks if task.outcome == "read"]
        changed = [task for task in tasks if _requires_read(archived.get(task.task_id), task)]
        parts = {}
        # The two counters tell the operator how many tasks cost a transfer.
        if changed:
            with self.phase(f"Чтение проекта {source.project_id}", len(changed)) as advance:
                for task in changed:
                    _, parts[task.task_id] = self.reader.read(source, task.task_id)
                    advance()
        kept = [task for task in tasks if task.task_id not in parts]
        if kept:
            with self.phase(f"Задачи проекта {source.project_id} без повторного чтения", len(kept)) as advance:
                for task in kept:
                    rows = _surviving_rows(by_task.get(task.task_id, raw.iloc[:0]), archived[task.task_id], task).copy()
                    rows["task_completed"] = [
                        None if is_missing(v) else explicitly_true(v) for v in rows.task_completed
                    ]
                    parts[task.task_id] = rows
                    advance()
        return source, concatenate([parts[task.task_id] for task in tasks])

    def _historical_csvs(self, changed: set[int]) -> dict[int, SourceTables]:
        """Recover previous CSV ownership when S3 can serve the pinned revision."""
        history = {}
        for index in sorted(changed):
            old = self.before.sources[index]
            if not isinstance(old, ObservedObject) or not old.version_id:
                continue
            try:
                with self.phase(f"Чтение предыдущей версии CSV {old.uri}", 1) as advance:
                    _, rows = self.reader.read(old)
                    advance()
            except ManagedDatasetError:
                # An expired version cannot establish ownership of a taskless row. Its stage ends as failed.
                continue
            history[index] = partition_source(old, rows, index, raw=False, save_tasks=False)
        return history

    def _result(
        self,
        sources: list[ObservedSource],
        rows: pd.DataFrame,
        tables: dict[str, pd.DataFrame],
        classes: SavedClasses,
    ) -> ManagedFetch:
        options = self.inputs.options
        # Archives keep their source labels; only the merged rows take the current class names.
        rows, relabelled = rewrite_labels(rows, classes)
        changes = (*registry_changes(self.inputs.previous.classes, classes), *relabelled)
        stage = "Снимок источников" + (" · " + "\n".join(changes) if changes else "")
        # Only a counted stage leaves a line in the command's output, so the changes are its count.
        with self.phase(stage, len(changes) or None) as advance:
            for _ in changes:
                advance()
            snapshot = FetchSnapshot(
                format="cveta2-managed-snapshot",
                schema_version=SNAPSHOT_VERSION,
                observed_at=self.inputs.observed_at,
                expected_parent=self.inputs.expected_parent,
                sources=sources,
                extended=ExtendedTables(raw=options.raw, save_tasks=options.save_tasks, archives=list(tables)),
            )
        return ManagedFetch(rows, snapshot, classes, tables)

    def _inventory(self) -> list[ObservedSource]:
        """Observe every declared source in declared order."""
        sources = []
        for selector in self.inputs.definition.sources:
            with self.phase(f"Инвентаризация {selector.type} {selector.identity[1]}"):
                sources.append(self.reader.inspect(selector))
        return sources

    def run(self) -> ManagedFetch:
        """Keep reviewed rows of the winning task, including a reviewer's deliberate removal."""
        before = self.inputs.previous
        options = self.inputs.options
        with self.phase("Чтение реестра классов"):
            # A retired number that the API returns again stops the update before any CVAT change or written file.
            classes = before.classes.refreshed(self.reader.fetch_registry(self.inputs.definition.api_url))
        if options.skip_validation:
            # A task promoted after its inventory would fail its read as changed during fetch.
            promote_sources(self.reader, self.inputs.definition.sources)
        sources = self._inventory()
        if (
            len(sources) == len(self.before.sources)
            and all(_same_annotation_inputs(old, new) for old, new in zip(self.before.sources, sources, strict=True))
            and not self._needs_repartition()
            and (not options.raw or self.before.extended.raw)
            and (not options.save_tasks or self.before.extended.save_tasks)
        ):
            tables = {
                path: table
                for path, table in before.tables.items()
                if (options.raw or path != "extended/raw.csv.tar.gz") and (options.save_tasks or "/.tasks/" not in path)
            }
            self._kept("CSV без повторного чтения", sum(isinstance(source, ObservedObject) for source in sources))
            for source in sources:
                if isinstance(source, ObservedProject):
                    stage = f"Задачи проекта {source.project_id} без повторного чтения"
                    self._kept(stage, sum(task.outcome == "read" for task in source.tasks))
            return self._result(sources, before.rows, tables, classes)

        self._kept("CSV без повторного чтения", sum(self._archived_object(source) is not None for source in sources))
        originals = {}
        groups = []
        for i, source in enumerate(sources):
            observed, frame = self._read(source)
            frame = with_task_completion(observed, frame)
            originals[source_archive(i)] = frame
            sources[i] = observed
            groups.append(partition_source(observed, frame, i, raw=options.raw, save_tasks=options.save_tasks))
        winners = ranked_candidates(groups, sources)
        baseline = self._baseline(sources, groups)
        changed_tasks = self._changed_tasks(sources)
        reviewed_ids = {}
        if not self.originals:
            legacy_rows = before.rows.reindex(columns=["image_name", "task_id"])
            reviewed_ids = {
                name: {nonnegative_id(value) or 0 for value in group.task_id}
                for name, group in legacy_rows.groupby("image_name", sort=False)
            }
        keep = set(before.rows.image_name) - winners.keys() - baseline.winners.keys()
        fresh = []
        for name, winner in winners.items():
            source = sources[winner.source_index]
            if (source.identity, winner.task_id) not in changed_tasks and baseline.retain(
                winner, source, reviewed_ids.get(name)
            ):
                keep.add(name)
            elif winner.outcome == "live":
                fresh.append(winner.rows.assign(split=self.inputs.known_splits.get(name, "")))
        rows = concatenate([before.rows.loc[before.rows.image_name.isin(keep)], *fresh])
        return self._result(sources, rows, extended_tables(groups, raw=options.raw) | originals, classes)

    def _baseline(self, sources: list[ObservedSource], groups: list[SourceTables]) -> ReviewBaseline:
        before = self.inputs.previous
        current = {source.identity: source for source in sources}
        unavailable = {
            i
            for i, old in enumerate(self.before.sources)
            if isinstance(old, ObservedObject) and not same_object(current.get(old.identity), old)
        }
        if self.originals:
            original_groups = []
            for index, old in enumerate(self.before.sources):
                rows = self.originals[old.identity]
                if isinstance(old, ObservedProject):
                    rows = rows.copy()
                    rows["task_completed"] = [
                        None if is_missing(v) else explicitly_true(v) for v in rows.task_completed
                    ]
                original_groups.append(partition_source(old, rows, index, raw=False, save_tasks=False))
            winners = ranked_candidates(original_groups, self.before.sources)
            return ReviewBaseline(
                self.before.sources,
                {
                    name: PriorWinner(item.task_id, -item.source_index, item.outcome != "live", item.rows)
                    for name, item in winners.items()
                },
                set(),
            )
        history = self._historical_csvs(unavailable)
        unavailable.difference_update(history)
        return ReviewBaseline.recover(
            before.snapshot,
            list(zip(sources, groups, strict=True)),
            (before.tables["extended/raw.csv.tar.gz"],) if before.snapshot.extended.raw else before.tables.values(),
            history,
            unavailable,
        )

    def _changed_tasks(self, sources: list[ObservedSource]) -> set[tuple[tuple[str, int], int]]:
        changed_tasks = set()
        for source in sources:
            old = self.prior.get(source.identity)
            if isinstance(source, ObservedProject) and isinstance(old, ObservedProject):
                previous_tasks = {task.task_id: task for task in old.tasks}
                for task in source.tasks:
                    if _requires_read(previous_tasks.get(task.task_id), task) or (source.host, source.organization) != (
                        old.host,
                        old.organization,
                    ):
                        changed_tasks.add((source.identity, task.task_id))
        return changed_tasks
