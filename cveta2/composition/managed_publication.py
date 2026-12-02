"""Connect managed publication to file, registry, image and ClearML adapters."""

from __future__ import annotations

import sys
from contextlib import contextmanager, redirect_stdout
from functools import partial
from threading import RLock
from typing import TYPE_CHECKING

from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.clearml.bundle import ClearMLStore, ManagedPublishRequest
from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.managed_images import matching_image_roots
from cveta2.adapters.files.managed_media import inspect_publication_media
from cveta2.adapters.files.managed_publication import (
    read_publication_draft,
    read_publication_parent,
    write_publication_preview,
)
from cveta2.adapters.files.managed_publish_state import LocalPublishState
from cveta2.adapters.s3.managed_media import read_external_image
from cveta2.application.ports.managed_publication import PublicationServices, PublishServices
from cveta2.application.use_cases.managed_publication import preview_publication as preview
from cveta2.application.use_cases.managed_publication import publish_dataset as publish
from cveta2.domain.managed.metadata import ManagedDatasetError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from cveta2.domain.bundle.models import Publication
    from cveta2.domain.configuration.models import ClearMLDestination
    from cveta2.domain.managed.publication import (
        ManagedPublicationPreview,
        PendingPublication,
        PublicationDraft,
        PublicationMedia,
        PublicationParent,
    )

_CLEARML_CONSOLE = RLock()


@contextmanager
def _clearml_console() -> Iterator[None]:
    # Dataset.create logs to stdout without a per-call setting. Keep the
    # redirect local to SDK calls and serialize our overlapping redirects.
    with _CLEARML_CONSOLE, redirect_stdout(sys.stderr):
        yield


def _read_parent(destination: ClearMLDestination, expected: str | None) -> PublicationParent | None:
    store = ClearMLStore()
    with _clearml_console():
        parent = store.latest(destination.project, destination.dataset)
    found = parent.dataset_id if parent else None
    if found != expected:
        raise ManagedDatasetError("The latest finalized ClearML version differs from the draft's expected parent.")
    if parent is None:
        return None
    metadata = parent.metadata_path
    with _clearml_console():
        annotations = store.parent_file(parent, "dataset.csv")
    if metadata is None or annotations is None:
        raise ManagedDatasetError("The expected ClearML parent lacks managed metadata or annotations.")
    read = read_publication_parent(metadata, annotations)
    if (read.definition.clearml.project, read.definition.clearml.dataset) != (destination.project, destination.dataset):
        raise ManagedDatasetError("The expected ClearML parent metadata belongs to a different dataset.")
    return read


def _read_external(uri: str) -> bytes:
    with phase("Чтение внешнего изображения S3"):
        return read_external_image(uri)


def _inspect_media(directory: Path, draft: PublicationDraft) -> PublicationMedia:
    locations = resolve_cache_locations()
    return inspect_publication_media(directory, draft, locations.folders, _read_external)


def preview_publication(
    directory: Path, output: Path | None = None, *, force_resplit: bool = False
) -> ManagedPublicationPreview:
    """Revalidate the draft and prepare a local preview using production adapters."""
    services = PublicationServices(
        read_draft=partial(read_publication_draft, phase=phase),
        read_parent=_read_parent,
        fetch_registry=HttpClassApi().fetch,
        inspect_media=_inspect_media,
        matching_roots=matching_image_roots,
        write_preview=partial(write_publication_preview, phase=phase),
        phase=phase,
    )
    return preview(directory, output, services, force_resplit=force_resplit)


def _request(directory: Path, receipt: PendingPublication) -> ManagedPublishRequest:
    return ManagedPublishRequest(
        receipt.destination, receipt.expected_parent, directory, receipt.manifest, receipt.child_id
    )


def _reconcile_child(directory: Path, receipt: PendingPublication) -> Publication | None:
    with _clearml_console():
        return ClearMLStore().reconcile_managed(_request(directory, receipt), phase=phase)


def _upload_child(directory: Path, receipt: PendingPublication, record: Callable[[str | None], None]) -> Publication:
    with _clearml_console():
        return ClearMLStore().publish_managed(_request(directory, receipt), record_pending=record, phase=phase)


def publish_dataset(directory: Path, *, force_resplit: bool = False) -> Publication:
    """Publish the current files or reconcile an outstanding ClearML request."""
    services = PublishServices(LocalPublishState(), preview_publication, _reconcile_child, _upload_child, phase)
    return publish(directory, services, force_resplit=force_resplit)
