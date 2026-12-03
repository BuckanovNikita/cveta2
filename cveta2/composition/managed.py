"""Bind the managed filesystem readers to operation progress."""

from pathlib import Path

from cveta2.adapters.execution.progress import ProgressEvent, observe_command_progress, observe_progress, phase
from cveta2.adapters.files import managed, managed_checkout, managed_yaml
from cveta2.domain.managed.metadata import ManagedDefinition
from cveta2.domain.managed.verification import ManagedVerificationResult

__all__ = [
    "ProgressEvent",
    "expected_parent",
    "observe_command_progress",
    "observe_progress",
    "parse_metadata",
    "read_metadata",
    "resolve_directory",
    "verify_version",
]


def resolve_directory(directory: str | Path) -> Path:
    """Resolve a local directory for a managed operation."""
    return managed.resolve_directory(Path(directory), phase=phase)


def parse_metadata(content: str | bytes) -> ManagedDefinition:
    """Decode an in-memory definition with the same format as the file reader."""
    with phase("Разбор dataset.yaml"):
        return managed_yaml.parse_metadata(content)


def read_metadata(directory: Path) -> ManagedDefinition:
    """Read the definition currently stored in a managed directory."""
    return managed.read_metadata(directory, phase=phase)


def expected_parent(directory: Path) -> str | None:
    """Read back the ClearML version that the directory's next publication must descend from."""
    return managed_checkout.expected_parent(directory, managed.read_snapshot(directory))


def verify_version(directory: Path) -> ManagedVerificationResult:
    """Read and validate the managed payload in the supplied directory."""
    return managed.verify_version(directory, phase=phase)
