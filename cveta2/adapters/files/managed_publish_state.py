"""Durable local publication intent, diagnostics and exclusive attempt workspace."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cveta2.adapters.files.managed_archives import PARTITION_ARCHIVES, ROOT_FILES, archive_member_name
from cveta2.adapters.files.manifests import fcntl
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.publication import PendingPublication

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cveta2.domain.bundle.models import Publication
    from cveta2.domain.managed.publication import ManagedPublicationPreview

_PENDING = Path(".cveta2/publication-pending.json")


def _lock_file(descriptor: int) -> None:
    if fcntl is not None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        locks = import_module("msvcrt")
        locks.locking(descriptor, locks.LK_NBLCK, 1)


def _publication_directory(directory: Path) -> Path:
    state = directory / _PENDING.parent
    try:
        state.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(state.lstat().st_mode):
            raise ManagedDatasetError(f"{state}: publication state requires a regular directory.")
    except OSError as error:
        raise ManagedDatasetError(f"Cannot access publication state ({type(error).__name__}): {state}") from error
    return state


@contextmanager
def publication_workspace(directory: Path) -> Iterator[Path]:
    """Keep the attempt exclusive until all remote and local state is settled."""
    state = _publication_directory(directory)
    lock = state / "publication.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError as error:
        raise ManagedDatasetError(f"Cannot open publication lock ({type(error).__name__}): {lock}") from error
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ManagedDatasetError(f"{lock}: expected a regular lock file.")
        try:
            _lock_file(descriptor)
        except (OSError, ImportError) as error:
            raise ManagedDatasetError(f"Cannot take the publication lock ({type(error).__name__}): {lock}") from error
        with TemporaryDirectory(prefix="publish-", dir=state) as holder:
            yield Path(holder)
    finally:
        os.close(descriptor)


def _write_atomic(path: Path, content: bytes) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(prefix=".publication-", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
        if hasattr(os, "O_DIRECTORY"):
            descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_pending(directory: Path) -> PendingPublication | None:
    path = directory / _PENDING
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ManagedDatasetError(f"{path}: expected a regular publication receipt file.")
        raw = path.read_bytes()
        receipt = PendingPublication.model_validate_json(raw)
    except FileNotFoundError:
        return None
    except (OSError, ValidationError) as error:
        raise ManagedDatasetError(f"Cannot read publication receipt ({type(error).__name__}): {path}") from error
    if not {*ROOT_FILES, *PARTITION_ARCHIVES} <= receipt.manifest.keys():
        raise ManagedDatasetError(f"{path}: publication receipt manifest is incomplete.")
    for name in receipt.manifest.keys() - set(ROOT_FILES):
        archive_member_name(name)
    return receipt


def _save_pending(directory: Path, receipt: PendingPublication) -> None:
    path = directory / _PENDING
    try:
        _write_atomic(path, receipt.model_dump_json(indent=2).encode())
    except OSError as error:
        child = f" for ClearML child {receipt.child_id}" if receipt.child_id else ""
        raise ManagedDatasetError(
            f"Cannot save publication receipt{child}: {path} ({type(error).__name__})."
        ) from error


def _manifest(directory: Path, paths: tuple[str, ...]) -> dict[str, str]:
    manifest: dict[str, str] = {}
    try:
        for name in paths:
            with (directory / name).open("rb") as stream:
                manifest[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise ManagedDatasetError(f"Cannot fingerprint staged publication ({type(error).__name__}).") from error
    return manifest


def _save_diagnostics(
    directory: Path, preview: ManagedPublicationPreview, *, failure: str | None = None
) -> ManagedPublicationPreview:
    report_path = directory / "report.json"
    errors_csv = directory / "errors.csv"
    try:
        report = json.loads(preview.report_path.read_bytes())
        rows = preview.errors_csv.read_bytes()
        if failure is not None:
            report["publication_failure"] = failure
        _write_atomic(errors_csv, rows)
        _write_atomic(report_path, (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
    except (OSError, ValueError) as error:
        raise ManagedDatasetError(
            f"Cannot retain publication diagnostics ({type(error).__name__}): {directory}"
        ) from error
    blockers = (*preview.blockers, failure) if failure is not None else preview.blockers
    return replace(preview, report_path=report_path, errors_csv=errors_csv, preview_directory=None, blockers=blockers)


def _finish_publication(directory: Path, receipt: PendingPublication, publication: Publication) -> None:
    result = {
        "dataset_id": publication.dataset_id,
        "version": publication.version,
        "destination": receipt.destination.model_dump(exclude_none=True),
        "expected_parent": receipt.expected_parent,
    }
    try:
        _write_atomic(
            directory / "publication.json", (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
        )
        report_path = directory / "report.json"
        report = _latest_report(report_path)
        report.pop("publication_failure", None)
        report["publication"] = result
        _write_atomic(report_path, (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
        (directory / _PENDING).unlink(missing_ok=True)
    except OSError as error:
        raise ManagedDatasetError(
            f"ClearML child {publication.dataset_id} is finalized. "
            f"Cannot finish local receipt ({type(error).__name__})."
        ) from error


def _latest_report(path: Path) -> dict[str, object]:
    if path.is_file() and not path.is_symlink():
        try:
            report: object = json.loads(path.read_bytes())
        except ValueError:
            return {}
        if isinstance(report, dict):
            return report
    return {}


class LocalPublishState:
    """Commit local publication checkpoints independently of the ClearML cache."""

    workspace = staticmethod(publication_workspace)
    read_pending = staticmethod(_read_pending)
    save_pending = staticmethod(_save_pending)
    manifest = staticmethod(_manifest)
    save_diagnostics = staticmethod(_save_diagnostics)
    finish = staticmethod(_finish_publication)
