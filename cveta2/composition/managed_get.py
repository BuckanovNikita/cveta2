"""Pin a remote managed version and install its independent local checkout."""

from pathlib import Path
from typing import TYPE_CHECKING

from cveta2.adapters.clearml.bundle import ClearMLStore
from cveta2.adapters.execution.progress import phase
from cveta2.adapters.files.managed import payload_paths, read_metadata, read_snapshot, resolve_directory
from cveta2.adapters.files.managed_archives import (
    PARTITION_ARCHIVES,
    ROOT_FILES,
    read_managed_csv,
    read_payload_bytes,
)
from cveta2.adapters.files.managed_checkout import (
    copy_checkout_file,
    staged_directory,
    write_checkout_receipt,
    write_known_splits,
)
from cveta2.domain.bundle.splits import published_splits
from cveta2.domain.managed.checkout import is_directory_name, parse_reference
from cveta2.domain.managed.metadata import ManagedDatasetError

if TYPE_CHECKING:
    from collections.abc import Callable

    from cveta2.adapters.clearml.bundle import PinnedClearMLDataset


def _check_manifest(advertised: list[str], expected: tuple[str, ...]) -> None:
    missing = [filename for filename in expected if filename not in advertised]
    if missing:
        raise ManagedDatasetError(f"ClearML dataset is missing managed payload files: {', '.join(missing)}.")
    if len(advertised) != len(expected):
        raise ManagedDatasetError("ClearML dataset manifest differs from the archives declared in snapshot.yaml.")


def _copy(pinned: "PinnedClearMLDataset", stage: Path, files: tuple[str, ...], advance: "Callable[[], None]") -> None:
    for filename in files:
        with phase(f"ClearML {pinned.receipt.version_id} · {filename}"):
            copy_checkout_file(pinned.cached_file(filename), stage / filename)
        advance()


def _restore(pinned: "PinnedClearMLDataset", output: Path) -> None:
    with staged_directory(output, allow_empty=True, phase=phase) as stage:
        with phase(f"Состав версии ClearML {pinned.receipt.version_id}"):
            advertised = pinned.manifest()
            missing = [filename for filename in ROOT_FILES if filename not in advertised]
            if missing and {"tasks.yaml", *PARTITION_ARCHIVES} <= set(advertised):
                raise ManagedDatasetError(
                    "This ClearML version uses the retired tasks.yaml layout, which is no longer read. "
                    "Create the dataset again with cveta2 dataset init."
                )
            if missing:
                raise ManagedDatasetError(f"ClearML dataset is missing managed payload files: {', '.join(missing)}.")
        with phase(f"Копирование файлов ClearML {pinned.receipt.version_id}", len(advertised)) as advance:
            roots = ("dataset.yaml", "snapshot.yaml", "tasks.csv")
            _copy(pinned, stage, roots, advance)
            definition = read_metadata(stage, phase=phase)
            if (definition.clearml.project, definition.clearml.dataset) != (
                pinned.receipt.project,
                pinned.receipt.dataset,
            ):
                raise ManagedDatasetError("dataset.yaml ClearML destination differs from the pinned version.")
            if definition.classes is None:
                raise ManagedDatasetError("The finalized version does not contain frozen classes in dataset.yaml.")
            with phase("Проверка состава управляемого набора"):
                expected = payload_paths(read_snapshot(stage, phase=phase))
                _check_manifest(advertised, expected)
            remaining = tuple(filename for filename in expected if filename not in roots)
            _copy(pinned, stage, remaining, advance)
        with phase("Сохранение квитанции версии ClearML"):
            write_checkout_receipt(stage, pinned.receipt.model_copy(update={"published_classes": definition.classes}))
            rows = read_managed_csv(read_payload_bytes(stage, "dataset.csv"), source="dataset.csv")
            write_known_splits(stage, published_splits(rows))


def _destination(output: str | Path | None, name: str) -> Path:
    if output is not None:
        return Path(output)
    if not is_directory_name(name):
        raise ManagedDatasetError("ClearML dataset name cannot select a local directory. Supply --output.")
    return Path(name)


def get_dataset(
    reference: str | None = None, *, version_id: str | None = None, output: str | Path | None = None
) -> Path:
    """Restore the selected finalized version and return its writable local path."""
    if (reference is None) == (version_id is None):
        raise ManagedDatasetError("Supply exactly one ClearML reference or --from-version ID.")
    destination = parse_reference(reference) if reference is not None else None
    if version_id is not None and (not version_id.strip() or not version_id.isprintable()):
        raise ManagedDatasetError("Supply a nonempty ClearML version ID.")
    with phase(f"Получение управляемого набора {reference if reference is not None else version_id}"):
        with phase("Поиск зафиксированной версии ClearML"):
            pinned = ClearMLStore().open_managed(destination, version_id)
        directory = _destination(output, pinned.receipt.dataset)
        _restore(pinned, directory)
        return resolve_directory(directory, phase=phase)
