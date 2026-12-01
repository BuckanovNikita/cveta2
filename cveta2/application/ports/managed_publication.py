"""Effects needed to prepare a managed publication preview."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    import pandas as pd

    from cveta2.application.ports.managed_progress import Phase
    from cveta2.domain.bundle.models import ApiClass
    from cveta2.domain.configuration.models import ClearMLDestination
    from cveta2.domain.managed.publication import (
        ManagedPublicationPreview,
        PublicationAttempt,
        PublicationDraft,
        PublicationMedia,
        PublicationParent,
    )


@dataclass(frozen=True)
class PublicationServices:
    """Files, parent, registry, inspected images and observable operation stages."""

    read_draft: Callable[[Path], PublicationDraft]
    read_parent: Callable[[ClearMLDestination, str | None], PublicationParent | None]
    fetch_registry: Callable[[str], Sequence[ApiClass]]
    inspect_media: Callable[[Path, PublicationDraft], PublicationMedia]
    matching_roots: Callable[[pd.DataFrame, Sequence[Sequence[Path]]], list[str]]
    write_preview: Callable[[Path, Path | None, PublicationAttempt], ManagedPublicationPreview]
    phase: Phase
