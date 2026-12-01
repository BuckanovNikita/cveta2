"""Public operations on a local managed dataset directory."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cveta2.composition.managed import (
    observe_progress,
    parse_metadata,
    read_metadata,
    resolve_directory,
    verify_version,
)
from cveta2.composition.managed_get import get_dataset
from cveta2.domain.managed.merge import FetchOptions
from cveta2.domain.managed.metadata import ManagedDefinition
from cveta2.domain.managed.verification import ManagedVerificationResult


@dataclass(frozen=True, slots=True)
class ManagedDataset:
    """A handle to a managed dataset directory whose files can be edited."""

    directory: Path
    observe_progress = staticmethod(observe_progress)

    @classmethod
    def init(  # noqa: PLR0913 - explicit source and output options in the public API.
        cls,
        directory: str | Path,
        *,
        reference: str,
        api_url: str,
        sources: Sequence[str],
        raw: bool = False,
        save_tasks: bool = False,
    ) -> "ManagedDataset":
        """Fetch ordered CVAT and S3 sources into a fresh, writable local draft."""
        from cveta2.composition.managed_init import initialize  # noqa: PLC0415 - load online adapters on first fetch.

        return cls(initialize(resolve_directory(directory), reference, api_url, sources, FetchOptions(raw, save_tasks)))

    @classmethod
    def open(cls, directory: str | Path) -> "ManagedDataset":
        """Resolve the directory and validate its current ``dataset.yaml``."""
        path = resolve_directory(directory)
        read_metadata(path)
        return cls(path)

    @classmethod
    def get(
        cls, reference: str | None = None, *, version_id: str | None = None, output: str | Path | None = None
    ) -> "ManagedDataset":
        """Create a writable local checkout of one finalized ClearML version."""
        return cls(get_dataset(reference, version_id=version_id, output=output))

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
