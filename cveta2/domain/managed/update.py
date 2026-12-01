"""Recover prior whole-image ownership from the rows available to a managed update."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

import pandas as pd

from cveta2.domain.managed.merge import CandidateRows, SourceTables
from cveta2.domain.managed.snapshot import FetchSnapshot, ObservedObject, ObservedProject, ObservedSource
from cveta2.domain.verification.cells import is_missing, nonnegative_id


@dataclass(frozen=True, order=True)
class PriorWinner:
    """Rank in the previous source order, with deletion retained for fallback."""

    task_id: int
    negative_index: int
    deleted: bool
    csv_rows: pd.DataFrame | None = field(default=None, compare=False)


def same_object(before: ObservedSource | None, now: ObservedObject) -> bool:
    """Reuse only objects with an unchanged version or ETag."""
    return isinstance(before, ObservedObject) and bool(now.version_id or now.etag) and before == now


def _archived_winners(
    sources: list[ObservedSource], archives: Iterable[pd.DataFrame]
) -> Iterator[tuple[str, PriorWinner]]:
    task_sources = {
        task.task_id: i
        for i, source in enumerate(sources)
        if isinstance(source, ObservedProject)
        for task in source.tasks
        if task.eligible
    }
    for archive in archives:
        for name, task, shape in (
            archive[["image_name", "task_id", "instance_shape"]].drop_duplicates().itertuples(index=False, name=None)
        ):
            key = nonnegative_id(task)
            if key is not None and key in task_sources:
                yield name, PriorWinner(key, -task_sources[key], shape == "deleted")


def _prior_candidates(before: ObservedSource, now: ObservedSource, group: SourceTables) -> Iterable[CandidateRows]:
    if isinstance(now, ObservedObject):
        return group.candidates if same_object(before, now) else ()
    if isinstance(before, ObservedProject) and (before.host, before.organization) == (now.host, now.organization):
        eligible = {task.task_id for task in before.tasks if task.eligible}
        return (item for item in group.candidates if item.task_id in eligible)
    return ()


@dataclass
class ReviewBaseline:
    """Prior source ownership available for distinguishing review edits from source changes."""

    sources: list[ObservedSource]
    winners: dict[str, PriorWinner]
    unavailable_csvs: set[int]

    @classmethod
    def recover(
        cls,
        snapshot: FetchSnapshot,
        groups: list[tuple[ObservedSource, SourceTables]],
        archives: Iterable[pd.DataFrame],
        historical_csvs: dict[int, SourceTables],
        unavailable_csvs: set[int],
    ) -> "ReviewBaseline":
        """Reconstruct previous winners from immutable tasks, CSV revisions and archive rows."""
        if snapshot.has_image_history:
            winners = {
                item.image_name: PriorWinner(item.task_id or 0, -item.source_index, item.outcome != "live")
                for item in snapshot.candidates
                if item.winner
            }
            return cls(snapshot.sources, winners, unavailable_csvs)

        winners = {}

        def record(name: str, candidate: PriorWinner) -> None:
            if name not in winners or candidate > winners[name]:
                winners[name] = candidate

        for name, candidate in _archived_winners(snapshot.sources, archives):
            record(name, candidate)
        for index, old_csv in historical_csvs.items():
            for item in old_csv.candidates:
                record(item.image_name, PriorWinner(item.task_id, -index, item.outcome != "live", item.rows))
        prior = {s.identity: (i, s) for i, s in enumerate(snapshot.sources)}
        for source, group in groups:
            if source.identity in prior:
                index, before = prior[source.identity]
                for item in _prior_candidates(before, source, group):
                    record(item.image_name, PriorWinner(item.task_id, -index, item.outcome != "live"))
        return cls(snapshot.sources, winners, unavailable_csvs)

    def retain(self, item: CandidateRows, source: ObservedSource, reviewed_ids: set[int] | None) -> bool:
        """Keep reviewed rows or their absence when the same annotation still wins."""
        if reviewed_ids is not None and reviewed_ids != {item.task_id}:
            return False
        prior = self.winners.get(item.image_name)
        if prior is None or prior.task_id != item.task_id:
            # A retained row can identify an immutable task after its old source becomes unavailable.
            return bool(item.task_id and reviewed_ids == {item.task_id})
        index = -prior.negative_index
        old_source = self.sources[index]
        if prior.deleted or old_source.identity != source.identity:
            return False
        if item.task_id:
            return True
        if not isinstance(source, ObservedObject) or any(i < index for i in self.unavailable_csvs):
            return False
        return same_object(old_source, source) or (
            prior.csv_rows is not None and _annotation_rows(prior.csv_rows) == _annotation_rows(item.rows)
        )


def _annotation_rows(rows: pd.DataFrame) -> list[tuple[tuple[str, str], ...]]:
    columns = sorted(set(rows.columns) - {"split", "image_path"})
    return sorted(
        tuple((col, str(cell)) for col, cell in zip(columns, values, strict=True) if not is_missing(cell))
        for values in rows[columns].itertuples(index=False, name=None)
    )
