"""Effects needed to prepare a managed publication preview."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from contextlib import AbstractContextManager
    from pathlib import Path

    import pandas as pd

    from cveta2.application.ports.managed_progress import Phase
    from cveta2.domain.bundle.models import Publication
    from cveta2.domain.configuration.models import ClearMLDestination
    from cveta2.domain.managed.publication import (
        ManagedPublicationPreview,
        MediaLookup,
        PendingPublication,
        PublicationAttempt,
        PublicationDraft,
        PublicationMedia,
        PublicationParent,
    )


class MediaSources(Protocol):
    """One check's image cache: look for the rows' files, sync the declared projects on a miss, inspect the rows."""

    def look(self) -> MediaLookup:
        """Look for every image of the draft where a sync would put it; a failed look reports a miss."""
        ...

    def sync(self) -> None:
        """Bring the shared cache folders up to date; failures warn."""
        ...

    def inspect(self) -> PublicationMedia:
        """Find every row's file in the cache the sync left and read its header."""
        ...


@dataclass(frozen=True)
class PublicationServices:
    """Files, parent, inspected images and observable operation stages; never the class API."""

    read_draft: Callable[[Path], PublicationDraft]
    read_parent: Callable[[ClearMLDestination, str | None], PublicationParent | None]
    media_sources: Callable[[Path, PublicationDraft], AbstractContextManager[MediaSources]]
    matching_roots: Callable[[pd.DataFrame, Sequence[Sequence[Path]]], list[str]]
    write_preview: Callable[[Path, Path | None, PublicationAttempt], ManagedPublicationPreview]
    phase: Phase


class PublishState(Protocol):
    """Local checkpoints and verified staging for one managed publication."""

    def workspace(self, directory: Path) -> AbstractContextManager[Path]:
        """Reserve the draft while the current operation records its outcome."""
        ...

    def read_pending(self, directory: Path) -> PendingPublication | None:
        """Load a prior uncertain publication or report its absence."""
        ...

    def save_pending(self, directory: Path, receipt: PendingPublication) -> None:
        """Persist intent before creation and the child ID after creation."""
        ...

    def manifest(self, directory: Path, paths: tuple[str, ...]) -> dict[str, str]:
        """Fingerprint the exact verified files."""
        ...

    def save_diagnostics(
        self, directory: Path, preview: ManagedPublicationPreview, *, failure: str | None = None
    ) -> ManagedPublicationPreview:
        """Retain the attempt's report and review CSV near the draft."""
        ...

    def finish(self, directory: Path, receipt: PendingPublication, publication: Publication) -> None:
        """Record verified success before retiring the pending write."""
        ...


class ReviewDraft(Protocol):
    """Prepare current publication bytes and diagnostics in an isolated output."""

    def __call__(self, directory: Path, output: Path, *, force_resplit: bool) -> ManagedPublicationPreview:
        """Run publication verification against the editable draft."""
        ...


@dataclass(frozen=True)
class PublishServices:
    """Boundary for verification, local state and exactly one remote child."""

    files: PublishState
    preview: ReviewDraft
    reconcile: Callable[[Path, PendingPublication], Publication | None]
    upload: Callable[[Path, PendingPublication, Callable[[str | None], None]], Publication]
    phase: Phase
