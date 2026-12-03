"""Install incremental generations from an edited draft or a pinned remote checkout."""

from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.managed import payload_paths, read_managed, resolve_directory
from cveta2.adapters.files.managed_archives import ROOT_FILES, read_extended_csv
from cveta2.adapters.files.managed_checkout import (
    read_checkout_receipt,
    read_known_splits,
    staged_directory,
    write_known_splits,
)
from cveta2.adapters.files.managed_draft import write_draft
from cveta2.adapters.files.managed_images import cache_projects_for_paths, matching_image_roots
from cveta2.application.use_cases.managed_update import IncrementalFetch, UpdateInputs
from cveta2.composition import managed_sources
from cveta2.composition.managed_get import get_dataset
from cveta2.domain.bundle.splits import published_splits
from cveta2.domain.managed.checkout import is_directory_name
from cveta2.domain.managed.merge import FetchOptions, ManagedFetch
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition, ManagedImageRoots


def _output(output: str | Path | None, definition: ManagedDefinition) -> Path:
    if output is not None:
        return Path(output)
    if not is_directory_name(definition.clearml.dataset):
        raise ManagedDatasetError("Supply --output to select a local directory.")
    return Path(definition.clearml.dataset)


def update_local(directory: Path, output: str | Path | None, options: FetchOptions, *, published: bool = False) -> Path:
    """Refresh a single captured input generation and stage the complete new draft."""
    with phase("Обновление управляемого набора"):
        payload = read_managed(directory, phase=phase)
        destination = _output(output, payload.definition)
        with staged_directory(destination, phase=phase) as stage:
            receipt = read_checkout_receipt(directory)
            parent = receipt.version_id if receipt is not None else payload.snapshot.expected_parent
            paths = payload_paths(payload.snapshot)
            tables = {path: read_extended_csv(directory, path, phase=phase) for path in paths[len(ROOT_FILES) :]}
            previous = ManagedFetch(payload.annotations, payload.snapshot, payload.classes, tables)
            known = read_known_splits(directory) | published_splits(payload.annotations)
            inputs = UpdateInputs(payload.definition, previous, parent, datetime.now(UTC).isoformat(), options, known)
            with managed_sources.open_sources() as reader, phase(f"Обновление источников · родитель {parent or 'нет'}"):
                result = IncrementalFetch(inputs, reader, phase).run()
                with phase("Поиск каталогов кэша изображений"):
                    roots = list(reader.roots)
                    if "image_path" in result.rows and result.rows.image_path.any():
                        roots.extend(cache_projects_for_paths(result.rows, resolve_cache_locations().folders))
                        roots.append(tuple(Path(path) for path in payload.definition.images.local_root))
                    images = ManagedImageRoots(local_root=matching_image_roots(result.rows, roots))
            definition = payload.definition.model_copy(update={"images": images})
            if published or (receipt is not None and receipt.published_classes == definition.classes):
                definition = definition.model_copy(update={"classes": None})
            write_draft(stage, definition, result, phase)
            write_known_splits(stage, known)
        return resolve_directory(destination, phase=phase)


def update_remote(
    reference: str | None, version_id: str | None, output: str | Path | None, options: FetchOptions
) -> Path:
    """Get one pinned version and use that exact checkout as the update baseline."""
    with phase("Получение родительской версии для обновления"), TemporaryDirectory(prefix="cveta2-parent-") as holder:
        checkout = get_dataset(reference, version_id=version_id, output=Path(holder) / "parent")
        return update_local(checkout, output, options, published=True)
