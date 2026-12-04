"""The class registry saved with a generation and the presence expected of each number."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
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
        if shared := _sharing_a_name(entry.api for entry in value if not entry.retired):
            # No box label could identify either class, so every expectation of them would stay unmet.
            raise ValueError(f"One name belongs to active classes {shared}; a name identifies one active class")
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
        """Take the current API records by registry number for a managed update.

        A surviving number gets the returned record and keeps the reviewer's
        ``is_empty``; a rename adds the former name to ``old_names``. A new number
        starts active with ``is_empty: false``. A number the API no longer returns
        keeps its last record and history, and is retired with ``is_empty: true`` the
        first time; a number already retired stays exactly as saved.
        """
        returned = {record.number: record for record in _distinct(records)}
        saved = {entry.api.number: entry for entry in self.classes}
        if returning := [number for number, entry in saved.items() if entry.retired and number in returned]:
            raise _returned_retired(returning)
        current = [
            _survivor(saved[number], record) if number in saved else _initial(record)
            for number, record in returned.items()
        ]
        absent = [_retire(entry) for number, entry in saved.items() if number not in returned]
        return type(self)(classes=[*current, *absent])


def registry_changes(before: SavedClasses, after: SavedClasses) -> tuple[str, ...]:
    """Describe what a refresh changed, by registry number: additions, API field changes and retirements.

    A number retired before the refresh stays silent while the API keeps omitting it.
    """
    old = {entry.api.number: entry for entry in before.classes}
    changes: list[str] = []
    for entry in after.classes:
        number, previous = entry.api.number, old.get(entry.api.number)
        if previous is None:
            changes.append(f"#{number} + {entry.api.name}")
        elif entry.retired and not previous.retired:
            changes.append(f"#{number} − {entry.api.name} (retired)")
        elif not entry.retired:
            changes.extend(_field_changes(number, previous.api, entry.api))
    return tuple(changes)


def _field_changes(number: int, before: ApiClass, after: ApiClass) -> list[str]:
    left = before.model_dump(mode="json", exclude_unset=True)
    right = after.model_dump(mode="json", exclude_unset=True)
    changes = []
    for key in sorted(left.keys() | right.keys()):
        if key not in left:
            changes.append(f"#{number} + {key}={right[key]!r}")
        elif key not in right:
            changes.append(f"#{number} − {key}={left[key]!r}")
        elif left[key] != right[key]:
            changes.append(f"#{number} {key}: {left[key]!r} → {right[key]!r}")
    return changes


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


def _sharing_a_name(records: Iterable[ApiClass]) -> str:
    """List the registry numbers whose records carry a name that another of them also carries."""
    numbers: dict[str, list[int]] = defaultdict(list)
    for record in records:
        numbers[record.name].append(record.number)
    return ", ".join(str(number) for group in numbers.values() if len(group) > 1 for number in sorted(group))


def _distinct(records: Sequence[ApiClass]) -> Sequence[ApiClass]:
    if len({record.number for record in records}) != len(records):
        raise ManagedDatasetError("The class API returned one registry number more than once.")
    if shared := _sharing_a_name(records):
        raise ManagedDatasetError(f"The class API returned one class name for registry numbers {shared}.")
    return records


def _returned_retired(numbers: Sequence[int]) -> ManagedDatasetError:
    """Name the numbers whose conflict the reviewer resolves by editing ``classes.yaml``."""
    noun = "registry number" if len(numbers) == 1 else "registry numbers"
    return ManagedDatasetError(
        f"The class API returned {noun} {', '.join(map(str, numbers))} again, "
        "which classes.yaml of the input records as retired. Resolve each conflict by hand: "
        "set retired: false to resume the class with its history and review its is_empty, "
        "or remove its entry to start it as a new class. Then run the update again."
    )


def _initial(record: ApiClass) -> ClassExpectation:
    return ClassExpectation(api=record, retired=False, old_names=[], is_empty=False)


def _survivor(entry: ClassExpectation, record: ApiClass) -> ClassExpectation:
    """Replace the API record and add the name it replaces to the history, which never holds the current name."""
    history = [*entry.old_names, entry.api.name]
    old_names = [name for name in dict.fromkeys(history) if name != record.name]
    return entry.model_copy(update={"api": record, "old_names": old_names})


def _retire(entry: ClassExpectation) -> ClassExpectation:
    """Expect no box of a class the API stopped returning, unless an earlier update already retired it."""
    return entry if entry.retired else entry.model_copy(update={"retired": True, "is_empty": True})
