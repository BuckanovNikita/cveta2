"""Bind a first managed fetch to live sources and an atomic local draft."""

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.managed import resolve_directory
from cveta2.adapters.files.managed_checkout import staged_directory
from cveta2.adapters.files.managed_draft import write_draft
from cveta2.adapters.files.managed_images import matching_image_roots
from cveta2.adapters.files.strict_yaml import validation_details
from cveta2.application.use_cases.managed_fetch import fetch_initial
from cveta2.composition import managed_sources
from cveta2.domain.managed.checkout import parse_reference
from cveta2.domain.managed.merge import FetchOptions
from cveta2.domain.managed.metadata import (
    DEFINITION_VERSION,
    CvatProjectSource,
    ManagedDatasetError,
    ManagedDefinition,
    ManagedImageRoots,
    ManagedSource,
    S3CsvSource,
)


def _selector(text: str) -> ManagedSource:
    if text.startswith("cvat:"):
        project = text.removeprefix("cvat:")
        if not project.isascii() or not project.isdecimal():
            raise ManagedDatasetError("Expected a numeric project ID after cvat:")
        return CvatProjectSource(type="cvat-project", project_id=int(project))
    return S3CsvSource(type="s3-csv", uri=text)


def initialize(directory: Path, reference: str, api_url: str, sources: Sequence[str], options: FetchOptions) -> Path:
    """Capture a fresh generation in a new directory or leave the output untouched."""
    with phase("Подготовка первого управляемого набора"):
        try:
            definition = ManagedDefinition(
                format="cveta2-managed",
                schema_version=DEFINITION_VERSION,
                clearml=parse_reference(reference),
                api_url=api_url,
                sources=[_selector(text) for text in sources],
                images=ManagedImageRoots(local_root=[]),
            )
        except ValidationError as error:
            raise ManagedDatasetError(validation_details(error)) from None
        with staged_directory(directory, phase=phase) as staging, managed_sources.open_sources() as reader:
            fetched = fetch_initial(definition, reader, phase, options, datetime.now(UTC).isoformat())
            with phase("Поиск каталогов кэша изображений"):
                images = ManagedImageRoots(local_root=matching_image_roots(fetched.rows, reader.roots))
            write_draft(staging, definition.model_copy(update={"images": images}), fetched, phase)
        return resolve_directory(directory, phase=phase)
