"""Public operations on a local managed dataset directory."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, overload

from cveta2.composition.managed import (
    observe_progress,
    parse_metadata,
    read_metadata,
    resolve_directory,
    verify_version,
)
from cveta2.composition.managed_get import get_dataset
from cveta2.domain.managed.merge import FetchOptions
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cveta2.domain.bundle.models import Publication
    from cveta2.domain.managed.publication import ManagedPublicationPreview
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
        skip_validation: bool = True,
    ) -> ManagedDataset:
        """Fetch ordered CVAT and S3 sources into a fresh, writable local draft.

        By default the call promotes completed annotation jobs in the declared CVAT
        projects before reading them; ``skip_validation=False`` turns that off.
        """
        from cveta2.composition.managed_init import initialize  # noqa: PLC0415 - load online adapters on first fetch.

        options = FetchOptions(raw=raw, save_tasks=save_tasks, skip_validation=skip_validation)
        return cls(initialize(Path(directory), reference, api_url, sources, options))

    def update(
        self,
        *,
        output: str | Path | None = None,
        raw: bool = False,
        save_tasks: bool = False,
        skip_validation: bool = True,
    ) -> ManagedDataset:
        """Refresh this local draft while retaining edits to unchanged annotations.

        By default the call promotes completed annotation jobs in the declared CVAT
        projects before reading them; ``skip_validation=False`` turns that off.
        """
        from cveta2.composition.managed_update import update_local  # noqa: PLC0415 - load online adapters on update.

        options = FetchOptions(raw=raw, save_tasks=save_tasks, skip_validation=skip_validation)
        return type(self)(update_local(self.directory, output, options))

    @classmethod
    def update_from(  # noqa: PLR0913 - explicit parent and output options in the public API.
        cls,
        reference: str | None = None,
        *,
        version_id: str | None = None,
        output: str | Path | None = None,
        raw: bool = False,
        save_tasks: bool = False,
        skip_validation: bool = True,
    ) -> ManagedDataset:
        """Pin a finalized remote version and install its updated child draft.

        By default the call promotes completed annotation jobs in the declared CVAT
        projects before reading them; ``skip_validation=False`` turns that off.
        """
        from cveta2.composition.managed_update import update_remote  # noqa: PLC0415 - load online adapters on update.

        options = FetchOptions(raw=raw, save_tasks=save_tasks, skip_validation=skip_validation)
        return cls(update_remote(reference, version_id, output, options))

    @classmethod
    def open(cls, directory: str | Path) -> ManagedDataset:
        """Resolve the directory and validate its current ``dataset.yaml``."""
        path = resolve_directory(directory)
        read_metadata(path)
        return cls(path)

    @classmethod
    def get(
        cls, reference: str | None = None, *, version_id: str | None = None, output: str | Path | None = None
    ) -> ManagedDataset:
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

    @overload
    def verify(
        self, *, for_publish: Literal[False] = False, output: None = None, force_resplit: Literal[False] = False
    ) -> ManagedVerificationResult: ...

    @overload
    def verify(
        self, *, for_publish: Literal[True], output: str | Path | None = None, force_resplit: bool = False
    ) -> ManagedPublicationPreview: ...

    def verify(
        self, *, for_publish: bool = False, output: str | Path | None = None, force_resplit: bool = False
    ) -> ManagedVerificationResult | ManagedPublicationPreview:
        """Check local evidence or prepare a publication using the saved classes and images."""
        if for_publish:
            # Keep the optional online adapters out of offline operation.
            from cveta2.composition.managed_publication import preview_publication  # noqa: PLC0415

            return preview_publication(
                self.directory, Path(output) if output is not None else None, force_resplit=force_resplit
            )
        if output is not None or force_resplit:
            raise ManagedDatasetError("Review output and force_resplit require for_publish=True.")
        return verify_version(self.directory)

    def publish(self, *, force_resplit: bool = False) -> Publication:
        """Verify the current draft and finalize a ClearML child, keeping local diagnostics."""
        # ClearML and image adapters are loaded for explicit publication.
        from cveta2.composition.managed_publication import publish_dataset  # noqa: PLC0415

        return publish_dataset(self.directory, force_resplit=force_resplit)
