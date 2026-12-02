"""Prepare publication results without writing to CVAT or ClearML."""

from __future__ import annotations

import shlex
from dataclasses import replace
from typing import TYPE_CHECKING

from cveta2.domain.class_registry import registry_differences
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.classes import freeze_classes
from cveta2.domain.managed.publication import ManagedPublicationError, PendingPublication, PublicationAttempt
from cveta2.domain.managed.publication_validation import publication_blockers, publication_changes, validate_annotations

if TYPE_CHECKING:
    from pathlib import Path

    from cveta2.application.ports.managed_publication import PublicationServices, PublishServices
    from cveta2.domain.bundle.models import Publication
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
            records = list(services.fetch_registry(draft.definition.api_url))
        with services.phase("Синхронизация кэша изображений"):
            caches = services.sync_media_sources(draft)
        with services.phase("Проверка изображений"):
            media = services.inspect_media(directory, draft, caches)
        with services.phase("Валидация строк, исправления и фиксация классов"):
            validation = validate_annotations(draft, records, parent, media)
            changes = replace(
                publication_changes(draft, validation, parent),
                registry_changes=registry_differences(draft.classes.records, records),
            )
            attempt = replace(attempt, media=media.inspection, validation=validation, changes=changes)
            blockers = publication_blockers(draft, validation, changes, force_resplit=force_resplit)
            saved = draft.classes.refreshed(records)
            classes = freeze_classes(records, validation.clean)
            if draft.definition.classes is not None and draft.definition.classes != classes:
                blockers = (*blockers, "dataset.yaml classes does not match the registry and cleaned annotation rows.")
            roots = services.matching_roots(validation.clean, media.projects)
            images = draft.definition.images.model_copy(update={"local_root": roots})
            definition = draft.definition.model_copy(update={"classes": classes, "images": images})
    except Cveta2Error as error:
        return replace(attempt, blockers=(str(error),))
    return replace(attempt, classes=saved, definition=definition, blockers=blockers)


def preview_publication(
    directory: Path, output: Path | None, services: PublicationServices, *, force_resplit: bool = False
) -> ManagedPublicationPreview:
    """Inspect the current draft and persist a complete local attempt."""
    with services.phase("Подготовка публикации управляемого датасета"):
        attempt = _validate(directory, services, force_resplit=force_resplit)
        return services.write_preview(directory, output, attempt)


def _reconcile(directory: Path, pending: PendingPublication, services: PublishServices) -> Publication | None:
    if pending.child_id is None:
        raise ManagedPublicationError(
            "The previous ClearML create request has an unknown outcome. Reconcile its child in ClearML "
            "and the local .cveta2/publication-pending.json receipt before retrying."
        )
    with services.phase(f"Сверка созданной версии ClearML {pending.child_id}"):
        result = services.reconcile(directory, pending)
        if result is not None:
            services.files.finish(directory, pending, result)
    return result


def _write_child(
    directory: Path, preview: ManagedPublicationPreview, services: PublishServices, prior: PendingPublication | None
) -> Publication:
    payload = preview.preview_directory
    destination = preview.destination
    if payload is None or destination is None:
        raise ManagedPublicationError("A staged managed publication is required.")
    with services.phase("Контрольные суммы файлов публикации"):
        manifest = services.files.manifest(payload, preview.payload_names)
    intent = PendingPublication(
        destination=destination,
        expected_parent=preview.expected_parent,
        manifest=manifest,
        child_id=prior.child_id if prior else None,
    )
    if prior is not None and prior != intent:
        raise ManagedPublicationError(
            f"The draft differs from the verified payload of unfinished ClearML child {prior.child_id}. "
            "Restore the earlier draft to resume that child, or reconcile it in ClearML."
        )

    def record(child_id: str | None) -> None:
        services.files.save_pending(directory, intent.model_copy(update={"child_id": child_id}))

    with services.phase("Запись версии в ClearML"):
        publication = services.upload(payload, intent, record)
    with services.phase("Запись результата публикации"):
        services.files.finish(directory, intent, publication)
    return publication


def _publish_current(
    directory: Path,
    workspace: Path,
    pending: PendingPublication | None,
    services: PublishServices,
    *,
    force_resplit: bool,
) -> Publication:
    preview = services.preview(directory, workspace / "verification", force_resplit=force_resplit)
    with services.phase("Сохранение отчёта и CSV проверки"):
        local = services.files.save_diagnostics(directory, preview)
    if not preview.ready:
        raise ManagedPublicationError("\n".join(preview.blockers), local)
    try:
        return _write_child(directory, preview, services, pending)
    except Cveta2Error as error:
        try:
            with services.phase("Сохранение результата незавершённой публикации"):
                result = services.files.save_diagnostics(directory, preview, failure=str(error))
        except Cveta2Error as diagnostic_error:
            raise ManagedPublicationError(f"{error}\n{diagnostic_error}", local) from error
        raise ManagedPublicationError(str(error), result) from error


def publish_dataset(directory: Path, services: PublishServices, *, force_resplit: bool = False) -> Publication:
    """Reconcile any outstanding write or publish a freshly verified exact child."""
    with services.phase("Публикация управляемого датасета"), services.files.workspace(directory) as workspace:
        pending = services.files.read_pending(directory)
        if pending is not None and (result := _reconcile(directory, pending, services)) is not None:
            return result
        return _publish_current(directory, workspace, pending, services, force_resplit=force_resplit)
