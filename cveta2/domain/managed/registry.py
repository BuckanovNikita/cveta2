"""The class registry saved with a generation and the presence expected of each number."""

from collections.abc import Sequence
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


def _distinct(records: Sequence[ApiClass]) -> Sequence[ApiClass]:
    if len({record.number for record in records}) != len(records):
        raise ManagedDatasetError("The class API returned one registry number more than once.")
    return records


def _initial(record: ApiClass) -> ClassExpectation:
    return ClassExpectation(api=record, retired=False, old_names=[], is_empty=False)
