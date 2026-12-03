"""Decode and encode the generated files of one managed generation."""

import csv
import io
from collections.abc import Sequence

import yaml
from pydantic import BaseModel, ValidationError

from cveta2.adapters.files.strict_yaml import load_strict_yaml, validation_details
from cveta2.domain.managed.inventory import TASK_COLUMNS, TaskRowError, observed_tasks, task_rows
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition
from cveta2.domain.managed.registry import SavedClasses
from cveta2.domain.managed.snapshot import FetchMetadata, FetchSnapshot, ObservedSource


def _decode[T: BaseModel](content: str | bytes, name: str, model: type[T]) -> T:
    try:
        raw = load_strict_yaml(content, name)
        return model.model_validate(raw, strict=True)
    except ValidationError as error:
        raise ManagedDatasetError(f"Invalid managed file {name}: {validation_details(error)}") from None
    except ValueError as error:
        raise ManagedDatasetError(str(error)) from None


def _encode(model: BaseModel) -> bytes:
    data = model.model_dump(mode="json", exclude_unset=True)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True).encode()


def parse_metadata(content: str | bytes, name: str = "dataset.yaml") -> ManagedDefinition:
    """Read the ordered source definition and optional frozen classes without I/O."""
    return _decode(content, name, ManagedDefinition)


def parse_classes(content: str | bytes, name: str = "classes.yaml") -> SavedClasses:
    """Read the saved registry records and the presence expected of each number."""
    return _decode(content, name, SavedClasses)


def _task_cells(content: bytes, name: str) -> list[list[str]]:
    try:
        text = content.decode("utf-8")
        if "\x00" in text:
            raise ManagedDatasetError(f"{name}: CSV contains a NUL byte.")
        rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as error:
        raise ManagedDatasetError(f"{name}: cannot parse CSV ({type(error).__name__}).") from None
    if not rows or tuple(rows[0]) != TASK_COLUMNS:
        raise ManagedDatasetError(f"{name}: the CSV header must be {','.join(TASK_COLUMNS)}.")
    return rows[1:]


def parse_snapshot(
    metadata: str | bytes, tasks: bytes, *, name: str = "snapshot.yaml", tasks_name: str = "tasks.csv"
) -> FetchSnapshot:
    """Join the fetch metadata with its task inventory and cross-check the two."""
    record = _decode(metadata, name, FetchMetadata)
    try:
        observed = observed_tasks(_task_cells(tasks, tasks_name), record.sources)
    except TaskRowError as error:
        raise ManagedDatasetError(f"{tasks_name}, row {error.position}: {error.reason}") from None
    try:
        return FetchSnapshot.assemble(record, observed)
    except ValidationError as error:
        raise ManagedDatasetError(
            f"Invalid managed files {name} and {tasks_name}: {validation_details(error)}"
        ) from None


def _dump_tasks(sources: Sequence[ObservedSource]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(TASK_COLUMNS)
    writer.writerows(task_rows(sources))
    return stream.getvalue().encode("utf-8")


def dump_classes(classes: SavedClasses) -> bytes:
    """Encode ``classes.yaml`` in registry order."""
    return _encode(classes)


def generated_files(definition: ManagedDefinition, snapshot: FetchSnapshot, classes: SavedClasses) -> dict[str, bytes]:
    """Encode the four generated root files that accompany ``dataset.csv``."""
    return {
        "dataset.yaml": _encode(definition),
        "snapshot.yaml": _encode(snapshot.metadata),
        "tasks.csv": _dump_tasks(snapshot.sources),
        "classes.yaml": dump_classes(classes),
    }
