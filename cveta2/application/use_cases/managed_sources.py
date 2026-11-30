"""Assemble complete managed candidates while reusing unchanged task records."""

from collections.abc import Callable

import pandas as pd
from loguru import logger

from cveta2.application.ports.execution import ConcurrentRunner
from cveta2.application.ports.managed_sources import (
    CvatSourceReader,
    ProjectState,
    S3CsvReader,
    SourceFiles,
)
from cveta2.domain.class_registry import ApiClass, registry_fingerprint
from cveta2.domain.managed.evidence import consistent_evidence, require_complete_evidence
from cveta2.domain.managed.models import (
    CvatIdentity,
    DatasetDefinition,
    ManagedError,
    ManagedSnapshot,
    ProjectConfig,
    ProjectDefinition,
    SourceDefinition,
    SourceSnapshot,
    TaskSnapshot,
    source_fingerprint,
)
from cveta2.domain.output import ignored_tasks_notice


def _warn_ignored(project: ProjectDefinition, state: ProjectState, inventory: list[TaskSnapshot]) -> None:
    """List live ignore-list tasks the way plain fetch does, leaving out ``silent`` entries."""
    listed = project.ignored_task_ids - project.silent_task_ids
    for line in ignored_tasks_notice(
        [(task.id, state.task_names.get(task.id, ""), task.updated_date) for task in inventory if task.id in listed]
    ):
        logger.warning(line)


def _select(
    inventory: list[TaskSnapshot], ignored: frozenset[int], reusable: dict[str, TaskSnapshot]
) -> tuple[dict[int, TaskSnapshot], list[TaskSnapshot]]:
    """Split live tasks into previous records kept unchanged and tasks to read from CVAT."""
    kept: dict[int, TaskSnapshot] = {}
    to_read: list[TaskSnapshot] = []
    for live in inventory:
        if live.id in ignored:
            continue
        old = reusable.get(str(live.id))
        if (
            old is not None
            and old.completed
            and live.completed
            and old.updated_date == live.updated_date
            and bool(old.tables)
        ):
            kept[live.id] = old
        else:
            to_read.append(live)
    return kept, to_read


def _cvat_source(  # noqa: PLR0913
    source: SourceDefinition,
    project: ProjectDefinition,
    previous: SourceSnapshot | None,
    *,
    reader: CvatSourceReader,
    files: SourceFiles,
    refresh: bool,
    runner: ConcurrentRunner,
    clock: Callable[[], float],
) -> SourceSnapshot:
    logger.info(f"Источник '{source.name}': CVAT, проект #{project.id}")
    started = clock()
    state = reader.inspect_project(project.id)
    reusable = (
        previous.tasks
        if previous is not None
        and previous.labels is not None
        and previous.type == "cvat"
        and previous.project_id == project.id
        and previous.labels_fingerprint == state.labels_fingerprint
        and not refresh
        else {}
    )
    inventory = sorted(state.tasks, key=lambda task: task.id)
    if len({task.id for task in inventory}) != len(inventory):
        raise ManagedError(f"Duplicate task ids in source {source.name}")
    _warn_ignored(project, state, inventory)
    kept, to_read = _select(inventory, project.ignored_task_ids, reusable)
    logger.info(
        f"Отбор задач: {len(to_read)} к чтению, {len(kept)} из прошлой версии; прошло {clock() - started:.1f} с"
    )

    def read(live: TaskSnapshot) -> TaskSnapshot | None:
        captured = reader.read_task(project.id, live)
        if captured is not None and (captured.id != live.id or captured.updated_date != live.updated_date):
            raise ManagedError(f"Task changed during fetch: {source.name}/{live.id}")
        return captured

    started = clock()
    outcomes = runner(to_read, read, max_workers=1, catch=(), desc="Reading tasks", unit="task")
    read_tasks = {live.id: outcome for live, outcome in zip(to_read, outcomes, strict=True)}
    tasks: dict[str, TaskSnapshot] = {}
    fetched: list[int] = []
    reused: list[int] = []
    skipped: list[int] = []
    for live in inventory:
        if live.id in kept:
            tasks[str(live.id)] = kept[live.id]
            reused.append(live.id)
        elif live.id in read_tasks:
            outcome = read_tasks[live.id]
            if outcome is None:
                skipped.append(live.id)
            elif isinstance(outcome, TaskSnapshot):
                tasks[str(live.id)] = outcome
                fetched.append(live.id)
    logger.info(
        f"Обработка задач: прошло {clock() - started:.1f} с; из прошлой версии: {len(reused)}, "
        f"загружено с CVAT: {len(fetched)}, без данных: {len(skipped)}"
    )
    return SourceSnapshot(
        name=source.name,
        type="cvat",
        project_id=project.id,
        tasks=tasks,
        labels_fingerprint=state.labels_fingerprint,
        labels=state.labels,
        tables=files.project_tables(list(tasks.values())),
        fetched=fetched,
        reused=reused,
        skipped=skipped,
    )


def fetch_sources(  # noqa: PLR0913
    config: ProjectConfig,
    definition: DatasetDefinition,
    *,
    registry: list[ApiClass],
    cvat: CvatSourceReader,
    s3: S3CsvReader,
    files: SourceFiles,
    runner: ConcurrentRunner,
    clock: Callable[[], float],
    previous: ManagedSnapshot | None = None,
    previous_cvat: CvatIdentity | None = None,
    parent_id: str | None = None,
    refresh: bool = False,
) -> tuple[ManagedSnapshot, pd.DataFrame]:
    """Capture every configured source; any read failure aborts the candidate.

    Previously published records are a source cache, never transformed training
    rows. Fresh inventory removes deleted tasks; per-source partitioning keeps
    task IDs from one project from superseding records in another.

    Reuse is decided per source: a source keeps its previous tasks while its
    name, type, CVAT project and labels match, and ignored tasks are skipped
    per task, so editing one source refetches at most that source. Every source
    is reset only by ``refresh``, legacy or inconsistent evidence (records
    missing or not matching their fingerprints), a class registry change or a
    change of the CVAT host or organization. ``previous_cvat`` is the identity
    the previous snapshot was captured under and must come from the same
    publication as ``previous``; when it is unknown, any source definition hash
    mismatch conservatively resets every source.
    """
    registry_hash = registry_fingerprint(registry)
    definition_hash = source_fingerprint(config, definition)
    legacy = previous is not None and not consistent_evidence(previous)
    invalidated = (
        refresh
        or previous is None
        or legacy
        or previous.registry_hash != registry_hash
        or (previous_cvat != config.cvat if previous_cvat is not None else previous.definition_hash != definition_hash)
    )
    old_sources = {source.name: source for source in previous.sources} if previous else {}
    sources: list[SourceSnapshot] = []
    for source in definition.sources:
        if source.type == "cvat":
            if source.project is None:
                raise ManagedError(f"Missing CVAT project for source {source.name}")
            snapshot = _cvat_source(
                source,
                config.projects[source.project],
                old_sources.get(source.name),
                reader=cvat,
                files=files,
                refresh=invalidated,
                runner=runner,
                clock=clock,
            )
        else:
            if source.uri is None:
                raise ManagedError(f"Missing S3 object for source {source.name}")
            logger.info(f"Источник '{source.name}': S3 CSV")
            started = clock()
            captured = s3.read_object(source.uri)
            logger.info(f"S3 CSV прочитан: прошло {clock() - started:.1f} с")
            snapshot = SourceSnapshot(
                name=source.name,
                type="s3-csv",
                uri=source.uri,
                content_hash=captured.content_hash,
                etag=captured.etag,
                version_id=captured.version_id,
                tables=files.csv_tables(captured.content, source.uri),
            )
        sources.append(snapshot)
    frames = [files.source_frame(source) for source in sources]
    frame = pd.concat(frames, ignore_index=True, sort=False)
    managed = ManagedSnapshot(
        definition_hash=definition_hash,
        registry_hash=registry_hash,
        registry=sorted(registry, key=lambda record: record.number),
        cvat=config.cvat,
        parent_id=parent_id,
        sources=sources,
        assignments=previous.assignments if previous else {},
        image_hashes=previous.image_hashes if previous else {},
    )
    require_complete_evidence(managed)
    return managed, frame
