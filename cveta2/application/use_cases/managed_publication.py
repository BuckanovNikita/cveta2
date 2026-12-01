"""Prepare publication results without writing to CVAT or ClearML."""

from __future__ import annotations

import shlex
from dataclasses import replace
from typing import TYPE_CHECKING

from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.classes import freeze_classes
from cveta2.domain.managed.publication import PublicationAttempt
from cveta2.domain.managed.publication_validation import publication_blockers, publication_changes, validate_annotations

if TYPE_CHECKING:
    from pathlib import Path

    from cveta2.application.ports.managed_publication import PublicationServices
    from cveta2.domain.managed.publication import ManagedPublicationPreview


def _validate(directory: Path, services: PublicationServices, *, force_resplit: bool) -> PublicationAttempt:
    attempt = PublicationAttempt()
    try:
        draft = services.read_draft(directory)
        attempt = replace(attempt, draft=draft)
        if [source.identity for source in draft.definition.sources] != [
            source.identity for source in draft.snapshot.sources
        ]:
            command = f"cveta2 dataset update --from-dir {shlex.quote(str(directory))}"
            return replace(attempt, blockers=(f"Sources changed since fetch. Refresh the draft with {command}.",))
        with services.phase("Проверка родительской версии ClearML"):
            parent = services.read_parent(draft.definition.clearml, draft.expected_parent)
        with services.phase("Чтение реестра классов"):
            records = services.fetch_registry(draft.definition.api_url)
        with services.phase("Проверка изображений"):
            media = services.inspect_media(directory, draft)
        with services.phase("Валидация строк, исправления и фиксация классов"):
            validation = validate_annotations(draft, records, parent, media)
            changes = publication_changes(draft, validation, parent)
            attempt = replace(attempt, media=media.inspection, validation=validation, changes=changes)
            blockers = publication_blockers(draft, validation, changes, force_resplit=force_resplit)
            classes = freeze_classes(records, validation.clean)
            if draft.definition.classes is not None and draft.definition.classes != classes:
                blockers = (*blockers, "dataset.yaml classes does not match the registry and cleaned annotation rows.")
            roots = services.matching_roots(validation.clean, media.projects)
            images = draft.definition.images.model_copy(update={"local_root": roots})
            definition = draft.definition.model_copy(update={"classes": classes, "images": images})
    except Cveta2Error as error:
        return replace(attempt, blockers=(str(error),))
    return replace(attempt, definition=definition, blockers=blockers)


def preview_publication(
    directory: Path, output: Path | None, services: PublicationServices, *, force_resplit: bool = False
) -> ManagedPublicationPreview:
    """Inspect the current draft and persist a complete local attempt."""
    with services.phase("Подготовка публикации управляемого датасета"):
        attempt = _validate(directory, services, force_resplit=force_resplit)
        return services.write_preview(directory, output, attempt)
