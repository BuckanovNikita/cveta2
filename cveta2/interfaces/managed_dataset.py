"""Public operations on a local managed dataset directory."""

from dataclasses import dataclass
from pathlib import Path

from cveta2.composition.managed import (
    observe_progress,
    parse_metadata,
    read_metadata,
    resolve_directory,
    verify_version,
)
from cveta2.domain.managed.metadata import ManagedDefinition
from cveta2.domain.managed.verification import ManagedVerificationResult


@dataclass(frozen=True, slots=True)
class ManagedDataset:
    """A handle to a managed dataset directory whose files can be edited."""

    directory: Path
    observe_progress = staticmethod(observe_progress)

    @classmethod
    def open(cls, directory: str | Path) -> "ManagedDataset":
        """Resolve the directory and validate its current ``dataset.yaml``."""
        path = resolve_directory(directory)
        read_metadata(path)
        return cls(path)

    @property
    def metadata(self) -> ManagedDefinition:
        """Read a fresh definition from the current ``dataset.yaml``."""
        return read_metadata(self.directory)

    @staticmethod
    def parse_yaml(text: str | bytes) -> ManagedDefinition:
        """Decode a managed definition from YAML text or UTF-8 bytes."""
        return parse_metadata(text)

    def verify(self) -> ManagedVerificationResult:
        """Verify the current payload's internal consistency using only local files."""
        return verify_version(self.directory)
