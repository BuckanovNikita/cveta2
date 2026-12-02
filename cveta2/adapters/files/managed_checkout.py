"""Staging and the local provenance receipt for managed dataset directories."""

import shutil
import stat
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import yaml
from pydantic import TypeAdapter, ValidationError

from cveta2.adapters.files.managed import read_generation
from cveta2.adapters.files.strict_yaml import load_strict_yaml, validation_details
from cveta2.application.ports.managed_progress import Phase
from cveta2.domain.managed.checkout import CheckoutReceipt
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.models import Split

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cveta2.domain.managed.snapshot import FetchSnapshot

_RECEIPT_PATH = Path(".cveta2/checkout.yaml")


def _check_output(directory: Path, *, allow_empty: bool) -> None:
    if directory.is_symlink() or (
        directory.exists() and (not allow_empty or not directory.is_dir() or any(directory.iterdir()))
    ):
        raise ManagedDatasetError(f"Output {directory} already exists. Choose a different --output directory.")


@contextmanager
def staged_directory(destination: Path, *, allow_empty: bool = False, phase: Phase = nullcontext) -> "Iterator[Path]":
    """Install the sibling stage in one rename once it reads back as a complete generation."""
    directory = destination.expanduser().absolute()
    _check_output(directory, allow_empty=allow_empty)
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cveta2-managed-", dir=directory.parent) as holder:
        stage = Path(holder) / "payload"
        stage.mkdir()
        yield stage
        with phase("Проверка записанного набора"):
            try:
                read_generation(stage, phase=phase)
            except ManagedDatasetError as error:
                raise ManagedDatasetError(str(error).replace(str(stage), str(directory))) from None
        _check_output(directory, allow_empty=allow_empty)
        try:
            stage.rename(directory)
        except OSError as error:
            raise ManagedDatasetError(f"Cannot install managed dataset at {directory}: {error}") from error


def copy_checkout_file(source: Path, target: Path) -> None:
    """Copy bytes to a new regular file, independent of the cache and its mode."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    mode = stat.S_IMODE(target.stat().st_mode)
    target.chmod(mode | stat.S_IRUSR | stat.S_IWUSR)


def write_checkout_receipt(directory: Path, receipt: CheckoutReceipt) -> None:
    """Record the pinned ID in the local bookkeeping subtree."""
    path = directory / _RECEIPT_PATH
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(receipt.model_dump(), allow_unicode=True), encoding="utf-8")


def read_checkout_receipt(directory: Path) -> CheckoutReceipt | None:
    """Read the recorded checkout provenance when the input was downloaded."""
    path = directory / _RECEIPT_PATH
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ManagedDatasetError(f"Cannot read managed checkout receipt {path}: {error}") from error
    try:
        raw = load_strict_yaml(content, str(path))
        receipt = CheckoutReceipt.model_validate(raw)
    except ValidationError as error:
        raise ManagedDatasetError(f"Invalid managed checkout receipt {path}: {validation_details(error)}") from None
    except ValueError as error:
        raise ManagedDatasetError(str(error)) from None
    return receipt


def expected_parent(directory: Path, snapshot: "FetchSnapshot") -> str | None:
    """Use the downloaded version ID for a checkout or the parent recorded by a draft."""
    receipt = read_checkout_receipt(directory)
    return receipt.version_id if receipt is not None else snapshot.expected_parent


_SPLITS_PATH = Path(".cveta2/splits.yaml")
_SPLITS = TypeAdapter(dict[str, Split])


def write_known_splits(directory: Path, assignments: dict[str, Split]) -> None:
    """Keep local split history available when a reviewed row is removed before the next update."""
    if assignments:
        path = directory / _SPLITS_PATH
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(assignments, allow_unicode=True, sort_keys=True), encoding="utf-8")


def read_known_splits(directory: Path) -> dict[str, Split]:
    """Recover previously observed assignments from this checkout or local draft."""
    path = directory / _SPLITS_PATH
    try:
        raw = load_strict_yaml(path.read_bytes(), str(path))
        return _SPLITS.validate_python(raw, strict=True)
    except FileNotFoundError:
        return {}
    except (OSError, ValidationError) as error:
        raise ManagedDatasetError(f"Cannot read known splits {path}: {validation_details(error)}") from None
    except ValueError as error:
        raise ManagedDatasetError(str(error)) from None
