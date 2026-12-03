"""The class registry saved with a generation and the presence expected of each number."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import Field, field_validator

from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedRecord


class ClassExpectation(ManagedRecord):
    """One registry number: its complete API record and the reviewer's presence expectation."""

    api: ApiClass
    retired: bool
    old_names: list[Annotated[str, Field(min_length=1)]]
    is_empty: bool

    @field_validator("old_names")
    @staticmethod
    def distinct_names(value: list[str]) -> list[str]:
        """Keep each historical name once."""
        if len(set(value)) != len(value):
            raise ValueError("Duplicate name in old_names")
        return value


class SavedClasses(ManagedRecord):
    """The content of ``classes.yaml``, ordered by registry number."""

    classes: list[ClassExpectation]

    @field_validator("classes")
    @staticmethod
    def ordered_registry(value: list[ClassExpectation]) -> list[ClassExpectation]:
        """Keep diffs stable across response reordering and require distinct numbers."""
        if len({entry.api.number for entry in value}) != len(value):
            raise ValueError("Duplicate registry number in classes")
        return sorted(value, key=lambda entry: entry.api.number)

    @classmethod
    def initial(cls, records: Sequence[ApiClass]) -> Self:
        """Expect a box of every class the API returned to a first fetch."""
        return cls(classes=[_initial(record) for record in _distinct(records)])

    @property
    def records(self) -> list[ApiClass]:
        """Return the saved API records in registry order."""
        return [entry.api for entry in self.classes]

    def refreshed(self, records: Sequence[ApiClass]) -> Self:
        """Take the current API records, carrying the saved choices of each surviving number."""
        saved = {entry.api.number: entry for entry in self.classes}
        return type(self)(
            classes=[
                saved[record.number].model_copy(update={"api": record}) if record.number in saved else _initial(record)
                for record in _distinct(records)
            ]
        )


@dataclass(frozen=True)
class AmbiguousLabel:
    """A label that several registry numbers claim as an old name or a retired record's last name."""

    numbers: tuple[int, ...]


type LabelResolution = ClassExpectation | AmbiguousLabel | None


class LabelResolver:
    """Resolve annotation labels to saved registry numbers.

    The current name of an active record wins. Only a label that names no active
    record is looked up among every record's ``old_names`` and the last API name of
    retired records; a single match identifies the class and several leave it
    ambiguous. A label that matches nothing resolves to ``None``.
    """

    def __init__(self, classes: SavedClasses) -> None:
        """Index the saved registry once for repeated lookups."""
        self._active: dict[str, list[ClassExpectation]] = defaultdict(list)
        self._fallback: dict[str, list[ClassExpectation]] = defaultdict(list)
        for entry in classes.classes:
            if not entry.retired:
                self._active[entry.api.name].append(entry)
            names = [*entry.old_names, entry.api.name] if entry.retired else entry.old_names
            for name in dict.fromkeys(names):
                self._fallback[name].append(entry)

    def identify(self, label: str) -> LabelResolution:
        """Return the saved entry the label identifies, an ambiguity, or ``None`` for an unknown label."""
        matches = self._active.get(label) or self._fallback.get(label, [])
        if not matches:
            return None
        if len(matches) > 1:
            return AmbiguousLabel(tuple(entry.api.number for entry in matches))
        return matches[0]

    def canonical(self, label: str) -> str | None:
        """Return the name to write for a resolved label, or ``None`` when it does not resolve.

        This is the record's current API name (a retired record keeps its last
        name), unless that name would resolve to a different number; then the label
        keeps its own spelling so the written row still identifies the same class.
        """
        entry = self.identify(label)
        if entry is None or isinstance(entry, AmbiguousLabel):
            return None
        return entry.api.name if self.identify(entry.api.name) is entry else label


def _distinct(records: Sequence[ApiClass]) -> Sequence[ApiClass]:
    if len({record.number for record in records}) != len(records):
        raise ManagedDatasetError("The class API returned one registry number more than once.")
    return records


def _initial(record: ApiClass) -> ClassExpectation:
    return ClassExpectation(api=record, retired=False, old_names=[], is_empty=False)
