"""Managed publication decisions and the filesystem-independent preview result."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, Field

from cveta2.domain.configuration.models import ClearMLDestination
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedRecord, SchemaVersion

if TYPE_CHECKING:
    from pathlib import Path, PurePosixPath

    import pandas as pd

    from cveta2.domain.managed.metadata import ManagedDefinition
    from cveta2.domain.managed.registry import SavedClasses
    from cveta2.domain.managed.snapshot import FetchSnapshot
    from cveta2.domain.models import Split
    from cveta2.domain.storage import CloudStorageInfo
    from cveta2.domain.verification.models import MediaInspection, ValidationResult


@dataclass(frozen=True)
class PublicationDraft:
    """The current editable definition, annotations and expected lineage."""

    definition: ManagedDefinition
    snapshot: FetchSnapshot
    classes: SavedClasses
    annotations: pd.DataFrame
    expected_parent: str | None
    payload_names: tuple[str, ...]


@dataclass(frozen=True)
class PublicationParent:
    """Definition and image assignments of the exact parent."""

    definition: ManagedDefinition
    annotations: pd.DataFrame


@dataclass(frozen=True)
class PublicationImageCache:
    """The available directories and effective S3 mapping of one declared project."""

    key: str
    roots: tuple[Path, ...]
    storage: CloudStorageInfo | None
    ignored_prefix: str | None
    listed_keys: frozenset[str] | None = None
    current_directory: PurePosixPath | None = None  # images/<organization>/<name>.<ID> below a folder root

    @property
    def current_directory_name(self) -> str | None:
        """The last component of the current-name directory."""
        return None if self.current_directory is None else self.current_directory.name

    @property
    def syncable(self) -> bool:
        """Whether the project's CVAT lookup gave both a cloud storage and a directory."""
        return self.storage is not None and self.current_directory is not None


@dataclass(frozen=True)
class MediaLookup:
    """What one look at the shared cache folders found for the images of a draft.

    An image *claims* a file of a syncable project when a sync of that
    project could create the file and the resolver would then use it for the
    image: by its S3 key, or by an ``image_path`` below one of the project's
    directories.
    """

    images: int  # distinct images that claim a file of a syncable project
    lacking: int  # of those, images with a claimed file that some writable folder lacks
    needs_listing: int  # images whose resolution needs a project's S3 listing
    # Per project, in the order looked at: claimed files no folder can give and no writable folder can take.
    unavailable: tuple[int, ...] = ()

    @property
    def sync_needed(self) -> bool:
        """Whether the sync could change what the check reads."""
        return self.lacking > 0 or self.needs_listing > 0


@dataclass(frozen=True)
class PublicationMedia:
    """Inspection results, stable local path cells and configured project mirrors."""

    inspection: MediaInspection
    paths: tuple[str, ...]
    projects: tuple[tuple[Path, ...], ...]


@dataclass(frozen=True)
class PublicationChanges:
    """Image changes relative to the parent and actionable validation counts."""

    added_images: tuple[str, ...] = ()
    removed_images: tuple[str, ...] = ()
    split_changes: tuple[tuple[str, Split, str], ...] = ()
    missing_split_images: tuple[str, ...] = ()
    quarantined_images: tuple[str, ...] = ()
    autofixes: int = 0


@dataclass(frozen=True)
class PublicationAttempt:
    """Validation evidence retained even when a publication is declined."""

    draft: PublicationDraft | None = None
    definition: ManagedDefinition | None = None
    validation: ValidationResult | None = None
    media: MediaInspection | None = None
    changes: PublicationChanges = PublicationChanges()
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True)
class ManagedPublicationPreview:
    """Diagnostics and exact staged payload for one current publication attempt."""

    report_path: Path
    errors_csv: Path
    preview_directory: Path | None
    destination: ClearMLDestination | None
    expected_parent: str | None
    payload_names: tuple[str, ...]
    changes: PublicationChanges
    blockers: tuple[str, ...]
    validation: ValidationResult | None

    @property
    def ready(self) -> bool:
        """Whether the validated payload is ready for publication."""
        return self.preview_directory is not None and not self.blockers

    @property
    def autofixes(self) -> int:
        """Number of successful repairs recorded by verification."""
        return self.changes.autofixes


type PayloadDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type ChildID = Annotated[str, Field(min_length=1)]


class PendingPublication(BaseModel):
    """Durable intent for one create request and the child it returned."""

    model_config = ManagedRecord.model_config
    format: Literal["cveta2-managed-publication"] = "cveta2-managed-publication"
    schema_version: SchemaVersion = 1
    destination: ClearMLDestination
    expected_parent: ChildID | None
    manifest: dict[str, PayloadDigest]
    child_id: ChildID | None


class ManagedPublicationError(ManagedDatasetError):
    """A declined or uncertain publication with the available local diagnostics."""

    def __init__(self, message: str, result: ManagedPublicationPreview | None = None) -> None:
        """Expose the verification result when the attempt reached that stage."""
        super().__init__(message)
        self.result = result
