"""Orchestrate the first managed fetch against observed source identities."""

from collections import defaultdict
from collections.abc import Sequence

import pandas as pd

from cveta2.application.ports.managed_progress import CountedPhase
from cveta2.application.ports.managed_sources import ManagedSourceReader
from cveta2.domain.managed.merge import (
    FetchOptions,
    ManagedFetch,
    SourceTables,
    concatenate,
    partition_source,
    ranked_candidates,
    source_archive,
    with_task_completion,
)
from cveta2.domain.managed.metadata import CvatProjectSource, ManagedDefinition, ManagedSource
from cveta2.domain.managed.registry import SavedClasses
from cveta2.domain.managed.snapshot import (
    SNAPSHOT_VERSION,
    ExtendedTables,
    FetchSnapshot,
    ObservedObject,
    ObservedSource,
)
from cveta2.domain.models import CSV_COLUMNS


def promote_sources(reader: ManagedSourceReader, sources: Sequence[ManagedSource]) -> None:
    """Promote in every declared CVAT project, in declared order; no call when there is none."""
    projects = [source for source in sources if isinstance(source, CvatProjectSource)]
    if projects:
        reader.promote_completed(projects)


def fetch_source(
    reader: ManagedSourceReader, source: ObservedSource, phase: CountedPhase, reason: str = ""
) -> tuple[ObservedSource, pd.DataFrame]:
    """Read each eligible task or CSV object once, carrying the actual observed identity.

    An update passes the ``reason`` it could not take the source's rows from its previous generation.
    """
    if isinstance(source, ObservedObject):
        # One object is counted so that the command output keeps a line for every downloaded CSV.
        with phase(f"Чтение CSV {source.uri}{reason}", 1) as advance:
            observed = reader.read(source)
            advance()
            return observed
    project_id = source.project_id
    parts = []
    tasks = [task for task in source.tasks if task.outcome == "read"]
    if tasks:
        with phase(f"Чтение проекта {project_id}{reason}", len(tasks)) as advance:
            for task in tasks:
                source, rows = reader.read(source, task.task_id)
                parts.append(rows)
                advance()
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
    definition: ManagedDefinition,
    reader: ManagedSourceReader,
    phase: CountedPhase,
    options: FetchOptions,
    observed_at: str,
) -> ManagedFetch:
    """Capture a complete inventory and merge its eligible source annotations."""
    with phase("Чтение реестра классов"):
        # A registry that repeats a number stops the fetch before any CVAT change.
        classes = SavedClasses.initial(reader.fetch_registry(definition.api_url))
    if options.skip_validation:
        # A task promoted after its inventory would fail its read as changed during fetch.
        promote_sources(reader, definition.sources)
    inventory = []
    originals = {}
    groups = []
    for index, selector in enumerate(definition.sources):
        with phase(f"Инвентаризация {selector.type} {selector.identity[1]}"):
            observed = reader.inspect(selector)
        observed, frame = fetch_source(reader, observed, phase)
        frame = with_task_completion(observed, frame)
        originals[source_archive(index)] = frame
        with phase(f"Разбор аннотаций {selector.identity[1]}"):
            groups.append(partition_source(observed, frame, index, raw=options.raw, save_tasks=options.save_tasks))
            inventory.append(observed)
    with phase("Слияние аннотаций и запись снимка источников"):
        winners = ranked_candidates(groups, inventory)
        retained = concatenate(
            [candidate.rows for candidate in winners.values() if candidate.outcome == "live"]
        ).assign(split="")
        tables = extended_tables(groups, raw=options.raw) | originals
        snapshot = FetchSnapshot(
            format="cveta2-managed-snapshot",
            schema_version=SNAPSHOT_VERSION,
            observed_at=observed_at,
            expected_parent=None,
            sources=inventory,
            extended=ExtendedTables(raw=options.raw, save_tasks=options.save_tasks, archives=list(tables)),
        )
    return ManagedFetch(retained, snapshot, classes, tables)
