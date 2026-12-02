"""Decode the two local managed payload contracts from supplied YAML."""

from pydantic import BaseModel, ValidationError

from cveta2.adapters.files.strict_yaml import load_strict_yaml, validation_details
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition
from cveta2.domain.managed.snapshot import FetchSnapshot


def _decode[T: BaseModel](content: str | bytes, name: str, model: type[T]) -> T:
    try:
        raw = load_strict_yaml(content, name)
        return model.model_validate(raw, strict=True)
    except ValidationError as error:
        raise ManagedDatasetError(f"Invalid managed file {name}: {validation_details(error)}") from None
    except ValueError as error:
        raise ManagedDatasetError(str(error)) from None


def parse_metadata(content: str | bytes, name: str = "dataset.yaml") -> ManagedDefinition:
    """Read the ordered source definition and optional frozen classes without I/O."""
    return _decode(content, name, ManagedDefinition)


def parse_snapshot(content: str | bytes, name: str = "tasks.yaml") -> FetchSnapshot:
    """Read and cross-check the inventory, candidate references and selected winners."""
    return _decode(content, name, FetchSnapshot)
