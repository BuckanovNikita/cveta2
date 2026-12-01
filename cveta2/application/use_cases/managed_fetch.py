"""Orchestrate the first managed fetch against observed source identities."""

from collections import defaultdict

import pandas as pd

from cveta2.application.ports.managed_progress import Phase
from cveta2.application.ports.managed_sources import ManagedSourceReader
from cveta2.domain.managed.merge import (
    FetchOptions,
    ManagedFetch,
    SourceTables,
    concatenate,
    frame_evidence,
    partition_source,
    ranked_candidates,
)
from cveta2.domain.managed.metadata import ManagedDefinition
from cveta2.domain.managed.snapshot import (
    ExtendedTables,
    FetchSnapshot,
    ObservedObject,
    ObservedProject,
    ObservedSource,
)
from cveta2.domain.models import CSV_COLUMNS


def fetch_source(
    reader: ManagedSourceReader, source: ObservedSource, phase: Phase
) -> tuple[ObservedSource, pd.DataFrame]:
    """Read each eligible task or CSV object once, carrying the actual observed identity."""
    if isinstance(source, ObservedObject):
        with phase(f"Чтение CSV {source.uri}"):
            return reader.read(source)
    project_id = source.project_id
    parts = []
    frames = {}
    for task in source.tasks:
        if task.outcome == "read":
            with phase(f"Чтение проекта {project_id}, задача {task.task_id}"):
                source, rows = reader.read(source, task.task_id)
                frames[task.task_id] = frame_evidence(rows)
                parts.append(rows)
    if isinstance(source, ObservedProject):
        source = source.model_copy(
            update={
                "tasks": [
                    task.model_copy(update={"frames": frames[task.task_id]}) if task.task_id in frames else task
                    for task in source.tasks
                ]
            }
        )
    return source, concatenate(parts)


def extended_tables(groups: list[SourceTables], *, raw: bool) -> dict[str, pd.DataFrame]:
    """Combine extended tables per path in declared project order."""
    tables: dict[str, list[pd.DataFrame]] = defaultdict(list)
    for name in ("obsolete", "in_progress", "deleted", *(("raw",) if raw else ())):
        tables[f"extended/{name}.csv.tar.gz"] = []
    for group in groups:
        for path, rows in group.extended.items():
            tables[path].append(rows)
    return {path: concatenate(parts).reindex(columns=list(CSV_COLUMNS)) for path, parts in tables.items()}


def fetch_initial(
    definition: ManagedDefinition, reader: ManagedSourceReader, phase: Phase, options: FetchOptions, observed_at: str
) -> ManagedFetch:
    """Capture a complete inventory and merge its eligible source annotations."""
    inventory = []
    groups = []
    for index, selector in enumerate(definition.sources):
        with phase(f"Инвентаризация {selector.type} {selector.identity[1]}"):
            observed = reader.inspect(selector)
        observed, frame = fetch_source(reader, observed, phase)
        with phase(f"Разбор аннотаций {selector.identity[1]}"):
            groups.append(partition_source(observed, frame, index, raw=options.raw, save_tasks=options.save_tasks))
            inventory.append(observed)
    with phase("Слияние аннотаций и запись снимка источников"):
        winners, candidates = ranked_candidates(groups, inventory)
        retained = concatenate(
            [candidate.rows for candidate in winners.values() if candidate.evidence.outcome == "live"]
        ).assign(split="")
        tables = extended_tables(groups, raw=options.raw)
        snapshot = FetchSnapshot(
            format="cveta2-managed-snapshot",
            schema_version=1,
            observed_at=observed_at,
            expected_parent=None,
            sources=inventory,
            candidates=candidates,
            extended=ExtendedTables(raw=options.raw, save_tasks=options.save_tasks, archives=list(tables)),
        )
    return ManagedFetch(retained, snapshot, tables)
