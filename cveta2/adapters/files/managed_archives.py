"""Read and write single-member CSV archives beneath a managed payload directory."""

from __future__ import annotations

import gzip
import re
import stat
import tarfile
import zlib
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from cveta2.adapters.files.verification import read_csv_bytes
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.models import CSV_COLUMNS
from cveta2.domain.output import CSV_WRITE_OPTIONS
from cveta2.domain.verification.models import DatasetInputError

if TYPE_CHECKING:
    import pandas as pd

    from cveta2.application.ports.managed_progress import Phase

ROOT_FILES = ("dataset.yaml", "snapshot.yaml", "tasks.csv", "classes.yaml", "dataset.csv")
PARTITION_ARCHIVES = (
    "extended/obsolete.csv.tar.gz",
    "extended/in_progress.csv.tar.gz",
    "extended/deleted.csv.tar.gz",
)
RAW_ARCHIVE = "extended/raw.csv.tar.gz"
_TASK_ARCHIVE = re.compile(r"extended/\.tasks/task_([1-9][0-9]*)\.csv\.tar\.gz")


def _source_archive(relative: str) -> bool:
    return re.fullmatch(r"extended/sources/source_(0|[1-9][0-9]*)\.csv\.tar\.gz", relative) is not None


def archive_task_id(relative: str) -> str | None:
    """Return the canonical task identifier for a per-task archive path."""
    match = _TASK_ARCHIVE.fullmatch(relative)
    return match[1] if match else None


def archive_member_name(relative: str) -> str:
    """Validate the archive path layout and return its sole permitted member name."""
    if (
        relative not in (*PARTITION_ARCHIVES, RAW_ARCHIVE)
        and archive_task_id(relative) is None
        and not _source_archive(relative)
    ):
        raise ManagedDatasetError("snapshot.yaml: invalid path in extended.archives.")
    return relative.rsplit("/", 1)[-1].removesuffix(".tar.gz")


def _payload_path(directory: Path, relative: str, *, writing: bool = False) -> Path:
    if relative not in ROOT_FILES:
        archive_member_name(relative)
    target = directory / relative
    current = directory
    try:
        for component in relative.split("/")[:-1]:
            current /= component
            if writing:
                current.mkdir(exist_ok=True)
            if not stat.S_ISDIR(current.lstat().st_mode):
                raise ManagedDatasetError(f"{target}: payload paths must use regular directories.")
        if not writing and not stat.S_ISREG(target.lstat().st_mode):
            raise ManagedDatasetError(f"{target}: expected a regular payload file.")
    except FileNotFoundError as error:
        raise ManagedDatasetError(f"{target}: required payload file is missing.") from error
    except OSError as error:
        raise ManagedDatasetError(f"{target}: cannot access payload path ({type(error).__name__}).") from error
    return target


def read_payload_bytes(directory: Path, relative: str) -> bytes:
    """Read a required regular file from the managed payload layout."""
    target = _payload_path(directory, relative)
    try:
        return target.read_bytes()
    except OSError as error:
        raise ManagedDatasetError(f"{target}: cannot read payload file ({type(error).__name__}).") from error


def _read_member(target: Path, expected: str) -> bytes:
    with gzip.open(target, "rb") as stream, tarfile.open(fileobj=stream, mode="r:") as archive:
        member = archive.next()
        if (
            member is None
            or member.name != expected
            or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
            or member.offset_data != tarfile.BLOCKSIZE
            or member.size < 0
        ):
            raise ManagedDatasetError(f"{target}: expected exactly one regular tar member named {expected}.")
        body = archive.extractfile(member)
        if body is None:
            raise ManagedDatasetError(f"{target}: expected a regular CSV member.")
        with body:
            data = body.read()
        # A tar ends in two zero blocks, with optional zero record padding.
        # Inspect the bytes through gzip EOF to check the trailer and detect
        # extra members even after an apparent end-of-archive marker.
        stream.seek(member.offset_data + member.size)
        padding = -member.size % tarfile.BLOCKSIZE + 2 * tarfile.BLOCKSIZE
        if stream.read(padding) != bytes(padding) or any(
            chunk.strip(b"\x00") for chunk in iter(lambda: stream.read(65536), b"")
        ):
            raise ManagedDatasetError(f"{target}: expected one tar member followed by end-of-archive padding.")
        return data


def read_managed_csv(data: bytes, *, source: str) -> pd.DataFrame:
    """Read an unambiguous managed CSV, preserving text cells."""
    if b"\x00" in data:
        raise ManagedDatasetError(f"{source}: CSV contains a NUL byte.")
    try:
        return read_csv_bytes(data, source=source)
    except DatasetInputError as error:
        detail = f"cannot parse CSV ({type(error.__cause__).__name__})." if error.__cause__ is not None else str(error)
        raise ManagedDatasetError(f"{source}: {detail}") from error


def read_extended_csv(directory: Path, relative: str, *, phase: Phase = nullcontext) -> pd.DataFrame:
    """Read and check the sole CSV without extracting any files to disk."""
    expected = archive_member_name(relative)
    with phase(f"Чтение {relative}"):
        target = _payload_path(directory, relative)
        try:
            data = _read_member(target, expected)
        except (tarfile.TarError, OSError, EOFError, zlib.error, ValueError) as error:
            raise ManagedDatasetError(f"{target}: invalid tar.gz archive ({type(error).__name__}).") from error
        table = read_managed_csv(data, source=str(target))
        if not _source_archive(relative) and tuple(table.columns) != CSV_COLUMNS:
            raise ManagedDatasetError(f"{target}: CSV header must match the standalone fetch schema.")
        return table


def write_extended_csv(directory: Path, relative: str, table: pd.DataFrame, *, phase: Phase = nullcontext) -> None:
    """Write one deterministic archive using the standalone fetch CSV schema."""
    expected = archive_member_name(relative)
    if not _source_archive(relative) and tuple(table.columns) != CSV_COLUMNS:
        raise ManagedDatasetError(f"{relative}: CSV header must match the standalone fetch schema.")
    with phase(f"Запись {relative}"):
        target = _payload_path(directory, relative, writing=True)
        try:
            with TemporaryDirectory(prefix=".managed-csv-", dir=target.parent) as temporary:
                staging = Path(temporary)
                csv_path = staging / expected
                archive_path = staging / target.name
                table.to_csv(csv_path, **CSV_WRITE_OPTIONS)
                with (
                    csv_path.open("rb") as content,
                    archive_path.open("wb") as compressed,
                    gzip.GzipFile(filename="", mode="wb", fileobj=compressed, mtime=0) as stream,
                    tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive,
                ):
                    member = tarfile.TarInfo(expected)
                    member.size = csv_path.stat().st_size
                    archive.addfile(member, content)
                archive_path.replace(target)
        except OSError as error:
            raise ManagedDatasetError(f"{target}: cannot write archive ({type(error).__name__}).") from error
