"""One-way migration of an older personal configuration: a fixed keep-list, a private backup and one atomic replace.

A current personal file gets one cleanup the same way: its cache sections are removed
once the global file it references lists shared cache folders.

Never touches a global configuration.
"""

import errno
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

import yaml
from pydantic import BaseModel, ValidationError

from cveta2.adapters.config.cache_locations import personal_cache_paths
from cveta2.adapters.config.project import (
    LegacyLayout,
    _check_nodes,
    _global_shaped,
    _stage_bytes,
    config_yaml_bytes,
    legacy_layout,
    read_config,
    write_personal_file,
)
from cveta2.adapters.config.settings import CacheConfig, CvatConfig, NetworkConfig, UploadConfig
from cveta2.domain.configuration.models import ConfigurationError, ProjectConfig
from cveta2.domain.errors import Cveta2Error

_SCHEMA_VERSION: Final = 1

# Keep-list: section -> (validating model, kept keys in output order).
_ADDRESS_KEYS: Final = ("host", "organization")
_KEPT: Final[tuple[tuple[str, type[BaseModel], tuple[str, ...]], ...]] = (
    ("cvat", CvatConfig, ("host", "organization", "username", "password", "request_timeout")),
    ("cache", CacheConfig, ("images_root", "tasks_root")),
    ("network", NetworkConfig, ("s3_workers", "cvat_workers", "retry_attempts", "retry_max_wait")),
    ("upload", UploadConfig, ("images_per_job", "image_quality")),
)
_PATH_KEYS: Final = ("images_root", "tasks_root")
# The personal sections that hold cache paths; shared cache folders replace both.
_CACHE_SECTIONS: Final = ("cache", "image_cache")
# Dropped sections reported by count, in report order.
_DROPPED: Final = (
    "sync_roots",
    "ignore",
    "clearml",
    "projects",
    "datasets",
    "image_cache",
    "cache.projects",
    "overrides",
)
_KNOWN_TOP_LEVEL: Final = frozenset(
    {
        "schema_version",
        "global_config",
        "project_config",
        "cvat",
        "cache",
        "network",
        "upload",
        "sync_roots",
        "ignore",
        "clearml",
        "projects",
        "datasets",
        "image_cache",
        "overrides",
    }
)
# Keys known inside a kept section but not kept: counted as dropped or ignored silently by name.
_KNOWN_INNER: Final = {"cache": frozenset({"projects"})}


@dataclass(frozen=True)
class MigrationReport:
    """What a migration kept and dropped, by fixed key names and counts only (ADR 0004)."""

    attached: bool
    kept: tuple[str, ...]
    dropped: tuple[tuple[str, int], ...]
    unknown: int
    invalid: tuple[str, ...]
    address_dropped: bool
    reference_dropped: bool
    # The result has no cache roots although the old file had some.
    cache_paths_removed: bool = False
    # Only the cache sections of a current file were removed (marker M3).
    cache_cleanup: bool = False


@dataclass(frozen=True)
class MigratedPersonal:
    """A current personal mapping and the report of how it was built."""

    document: dict[str, object]
    report: MigrationReport


def _count(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, Mapping | list):
        return len(value)
    return 1


def _dropped_counts(raw: Mapping[object, object]) -> tuple[tuple[str, int], ...]:
    cache = raw.get("cache")
    counts: list[tuple[str, int]] = []
    for name in _DROPPED:
        if name == "cache.projects":
            count = _count(cache.get("projects")) if isinstance(cache, Mapping) else 0
        else:
            count = _count(raw.get(name))
        if count:
            counts.append((name, count))
    return tuple(counts)


def _unknown_count(raw: Mapping[object, object]) -> int:
    unknown = sum(1 for key in raw if key not in _KNOWN_TOP_LEVEL)
    for section, _model, keys in _KEPT:
        body = raw.get(section)
        if isinstance(body, Mapping):
            known = set(keys) | _KNOWN_INNER.get(section, frozenset())
            unknown += sum(1 for key in body if key not in known)
    return unknown


def _has_text(value: object) -> bool:
    return value is not None and value != ""


def _kept_value(model: type[BaseModel], section: str, key: str, value: object) -> tuple[bool, bool]:
    """Return ``(write, invalid)`` for one kept value."""
    if value is None or value == "":
        return False, False
    if section == "cache" and key in _PATH_KEYS:
        return isinstance(value, str), not isinstance(value, str)
    try:
        validated = model.model_validate({key: value})
    except ValidationError:
        return False, True
    return getattr(validated, key) is not None, False


def _build_section(
    body: Mapping[object, object], section: str, model: type[BaseModel], keys: tuple[str, ...], *, attached: bool
) -> tuple[dict[str, object], list[str]]:
    """Return the values to write for one kept section and the dotted keys rejected."""
    written: dict[str, object] = {}
    invalid: list[str] = []
    for key in keys:
        if key not in body or (attached and section == "cvat" and key in _ADDRESS_KEYS):
            continue
        write, bad = _kept_value(model, section, key, body[key])
        if bad:
            invalid.append(f"{section}.{key}")
        elif write:
            written[key] = body[key]
    return written, invalid


def build_migrated(
    raw: Mapping[object, object], *, global_config: str | None, drop_cache_roots: bool = False
) -> MigratedPersonal:
    """Build a current personal mapping from an older one.

    ``global_config`` is the reference to write, chosen by the caller; ``None`` builds a standalone file.
    ``drop_cache_roots`` leaves the ``cache`` section out: the referenced global file lists shared
    cache folders, so the personal cache roots would never be used.
    """
    attached = global_config is not None
    document: dict[str, object] = {}
    if attached:
        document["schema_version"] = _SCHEMA_VERSION
        document["global_config"] = global_config
    kept: list[str] = []
    invalid: list[str] = []
    cache_paths_removed = False
    for section, model, keys in _KEPT:
        body = raw.get(section)
        if body is None:
            continue
        if not isinstance(body, Mapping):
            invalid.append(section)
            continue
        written, rejected = _build_section(body, section, model, keys, attached=attached)
        invalid.extend(rejected)
        if not written:
            continue
        if drop_cache_roots and section == "cache":
            cache_paths_removed = True
            continue
        document[section] = written
        kept.append(section)
    cvat = raw.get("cvat")
    address_dropped = attached and isinstance(cvat, Mapping) and any(_has_text(cvat.get(key)) for key in _ADDRESS_KEYS)
    reference_dropped = not attached and (raw.get("global_config") is not None or raw.get("project_config") is not None)
    report = MigrationReport(
        attached=attached,
        kept=tuple(kept),
        dropped=_dropped_counts(raw),
        unknown=_unknown_count(raw),
        invalid=tuple(invalid),
        address_dropped=address_dropped,
        reference_dropped=reference_dropped,
        cache_paths_removed=cache_paths_removed,
    )
    return MigratedPersonal(document=document, report=report)


def remove_personal_cache_sections(raw: Mapping[object, object]) -> MigratedPersonal:
    """Build a current personal mapping from a current one by leaving out its cache sections.

    Nothing else is touched and the key order is kept: the file was current already.
    """
    document = cast("dict[str, object]", {key: value for key, value in raw.items() if key not in _CACHE_SECTIONS})
    report = MigrationReport(
        attached=True,
        kept=tuple(key for key in document if key not in ("schema_version", "global_config")),
        dropped=(),
        unknown=0,
        invalid=(),
        address_dropped=False,
        reference_dropped=False,
        cache_paths_removed=True,
        cache_cleanup=True,
    )
    return MigratedPersonal(document=document, report=report)


# What the pre-flight does to a personal file: an older layout, or the cache cleanup of a current file (M3).
MigrationKind = LegacyLayout | Literal["cache_cleanup"]
MigrationObstacle = Literal["foreign_owner", "read_only_file", "read_only_directory", "write_failed", "changing"]

_OBSTACLE_REASONS: Final[dict[MigrationObstacle, str]] = {
    "foreign_owner": "the file belongs to another user",
    "read_only_file": "the file is read-only",
    "read_only_directory": "its directory is not writable",
    "write_failed": "writing failed",
    "changing": "the file kept changing during the migration",
}
# Reads of the personal file, the last one confirming the bytes the replace is built from.
_PASSES: Final = 3
# fsync errors that mean "a directory cannot be synced here", not "the write failed".
_UNSYNCABLE: Final = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EBADF})


class PersonalMigrationBlockedError(ConfigurationError):
    """An older personal file cannot be rewritten; names the file and the kind of obstacle."""

    def __init__(
        self, path: Path, obstacle: MigrationObstacle, detail: str = "", *, cache_cleanup: bool = False
    ) -> None:
        """Name *path* and the fixed reason for *obstacle*; *detail* is an exception class name only.

        *cache_cleanup* marks a blocked cache cleanup of a current file, which no command needs.
        """
        self.path = path
        self.obstacle = obstacle
        self.cache_cleanup = cache_cleanup
        reason = _OBSTACLE_REASONS[obstacle]
        if obstacle == "write_failed" and detail:
            reason = f"{reason} ({detail})"
        super().__init__(
            f"Personal configuration {path} has an older layout but cannot be migrated: {reason}; "
            "fix this and run the command again"
        )


@dataclass(frozen=True)
class PersonalMigration:
    """A migrated personal file, its private backup and the report of what was kept."""

    path: Path
    backup: Path
    report: MigrationReport
    leftover_journal: bool


def _read_regular(target: Path) -> tuple[os.stat_result, bytes] | None:
    """Return the status and bytes of a regular file; anything else, or any failure, is the command's to report."""
    try:
        status = target.stat()
        # A missing file, a directory, a FIFO or a device is left alone; reading a FIFO would block.
        if not stat.S_ISREG(status.st_mode):
            return None
        return status, target.read_bytes()
    except OSError:
        return None


def _joined(reference: str, personal: Path) -> Path:
    """Join a saved reference like the reader does: relative to the personal file, ``~`` not expanded."""
    candidate = Path(reference)
    return candidate if candidate.is_absolute() else personal.parent / candidate


def _global_lists_cache_folders(path: Path) -> bool:
    """Tell whether the global file at *path* loads and lists a shared cache folder.

    A file that is missing or does not load lists none: the command reports it itself.
    """
    try:
        return path.is_file() and bool(ProjectConfig.model_validate(read_config(path)).cache_folders)
    except (Cveta2Error, OSError, ValueError, RecursionError):
        # ValueError covers pydantic's ValidationError and a YAML scalar that cannot be built.
        return False


def _cache_cleanup_applies(content: bytes, selected_global: Path | None, personal: Path) -> bool:
    """Tell whether *content* is a current personal file whose cache sections are to be removed (M3).

    It is when the global file the personal file itself references lists shared cache folders, that
    file is the one this command selected, and the personal file holds a cache path. Only a file the
    strict reader accepts qualifies: a lenient load would silently pick one of two duplicated keys,
    and the rewrite would then drop the other one's values (the file holds the CVAT password).
    """
    try:
        node = yaml.compose(content, Loader=yaml.SafeLoader)
        if node is not None:
            _check_nodes(node, set(), personal)
        raw: object = yaml.safe_load(content)
    except (yaml.YAMLError, ValueError, RecursionError, Cveta2Error):
        # A current file with a typo, or with keys the strict reader refuses, is left to the command.
        return False
    if not isinstance(raw, dict) or _global_shaped(cast("dict[str, object]", raw)):
        return False
    reference = raw.get("global_config")
    if raw.get("schema_version") != _SCHEMA_VERSION or not isinstance(reference, str) or not reference.strip():
        return False
    try:
        own = _joined(reference, personal).resolve()
        if selected_global is not None and selected_global.expanduser().resolve() != own:
            return False
    except (OSError, RuntimeError, ValueError):
        # ValueError: a reference no path can hold (an embedded NUL).
        return False
    # The global file is read only when the personal file holds a cache path.
    return bool(personal_cache_paths(cast("Mapping[object, object]", raw))) and _global_lists_cache_folders(own)


def _detect(content: bytes, target: Path, selected_global: Path | None, *, personal: Path) -> MigrationKind | None:
    """Decide whether *content* at *target* is to be rewritten: an older layout, or a cache cleanup.

    The global file selected for this command is never migrated as a personal file.
    *personal* is the path the file was named by; a relative reference is joined to its directory.
    """
    if selected_global is not None:
        try:
            if selected_global.expanduser().resolve() == target:
                return None
        except (OSError, RuntimeError):
            pass  # an unresolvable selection cannot be this file
    layout = legacy_layout(content)
    if layout is not None:
        return layout
    return "cache_cleanup" if _cache_cleanup_applies(content, selected_global, personal) else None


def _exists(path: Path) -> bool:
    """Tell whether *path* exists; a path that cannot be checked counts as missing."""
    try:
        return path.exists()
    except OSError:
        return False


def _is_file(path: Path) -> bool:
    """Tell whether *path* is a regular file; a path that cannot be checked counts as none."""
    try:
        return path.is_file()
    except OSError:
        return False


def _reference(raw: Mapping[object, object], personal: Path, selected_global: Path | None) -> str | None:
    """Choose the reference to write: the selected global file, else the file's own usable reference."""
    if selected_global is not None:
        try:
            selected = selected_global.expanduser()
            if _is_file(selected):
                return str(selected.resolve())
        except (OSError, RuntimeError):
            pass  # a selection that cannot be resolved is not usable
    value = raw.get("global_config")
    if value is None:
        value = raw.get("project_config")
    if not isinstance(value, str) or not value.strip():
        return None
    return value if _is_file(_joined(value, personal)) else None


def _obstacle(target: Path, status: os.stat_result) -> MigrationObstacle | None:
    if hasattr(os, "getuid") and status.st_uid != os.getuid():
        return "foreign_owner"
    # Mode 0444 counts as read-only even for a process that could replace the file anyway.
    if status.st_mode & 0o200 == 0 or not os.access(target, os.W_OK):
        return "read_only_file"
    if not os.access(target.parent, os.W_OK | os.X_OK):
        return "read_only_directory"
    return None


def _backup_bytes(candidate: Path, status: os.stat_result) -> bytes | None:
    """Return an existing backup's bytes; a link, a directory, a FIFO or an unreadable file gives ``None``."""
    if not stat.S_ISREG(status.st_mode):
        return None  # never followed or read: a FIFO would block
    try:
        return candidate.read_bytes()
    except OSError:
        return None


def _sync_directory(directory: Path) -> None:
    """Commit *directory*'s entries to disk, so a backup link survives a crash after the replace."""
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return  # a directory that cannot be opened (Windows, or no read permission) cannot be synced
    try:
        os.fsync(descriptor)
    except OSError as error:
        # A platform or filesystem that cannot sync a directory says so; any other error is a failed write.
        if error.errno not in _UNSYNCABLE:
            raise
    finally:
        os.close(descriptor)


def _backup_name(target: Path, number: int) -> Path:
    """Return the *number*-th backup candidate: ``<name>.pre-migration.bak``, then ``-2``, ``-3``, ..."""
    suffix = "" if number == 1 else f"-{number}"
    return target.with_name(f"{target.name}.pre-migration{suffix}.bak")


def _write_backup(target: Path, content: bytes) -> Path:
    """Keep *content* in a private file beside *target*, never overwriting a different backup.

    Candidates are examined in order: one with the same bytes is reused, an empty one is
    replaced, anything else is left alone. The name carries nothing derived from *content*.
    """
    number = 1
    while True:
        candidate = _backup_name(target, number)
        try:
            existing = candidate.lstat()
        except FileNotFoundError:
            stage = _stage_bytes(candidate, content, "backup")
            try:
                os.link(stage, candidate)
            except FileExistsError:
                continue  # another writer claimed the name: examine it again
            finally:
                stage.unlink(missing_ok=True)
            return candidate
        kept = _backup_bytes(candidate, existing)
        if kept == content:
            if hasattr(os, "getuid") and existing.st_uid == os.getuid():
                candidate.chmod(0o600)
            return candidate
        if kept == b"":
            stage = _stage_bytes(candidate, content, "backup")
            try:
                stage.replace(candidate)
            finally:
                stage.unlink(missing_ok=True)
            return candidate
        number += 1


def _build(
    kind: MigrationKind, raw: Mapping[object, object], personal: Path, selected_global: Path | None
) -> MigratedPersonal:
    """Build the file to write for *kind*: a cache cleanup, or an older layout brought to the current one."""
    if kind == "cache_cleanup":
        return remove_personal_cache_sections(raw)
    reference = _reference(raw, personal, selected_global)
    drop = reference is not None and _global_lists_cache_folders(_joined(reference, personal))
    return build_migrated(raw, global_config=reference, drop_cache_roots=drop)


def migrate_personal_file(personal: Path, *, selected_global: Path | None) -> PersonalMigration | None:
    """Rewrite an older personal file in place as a current one, keeping a private backup of its bytes.

    A current file is rewritten the same way without its cache sections when the global file it
    references lists shared cache folders. *selected_global* is the global file selected for this
    command, never the file's own reference. Returns ``None`` when there is nothing to migrate: a
    current file with nothing to clean up, the selected global file, or a file that is missing, not
    regular or unreadable. A file that is rewritten meanwhile is examined again; one that needs
    nothing by then is not replaced.
    """
    try:
        target = personal.resolve()
    except (OSError, RuntimeError):
        return None
    current = _read_regular(target)
    cleanup = False
    for _ in range(_PASSES):
        if current is None:
            return None
        status, content = current
        kind = _detect(content, target, selected_global, personal=personal)
        if kind is None:
            return None
        cleanup = kind == "cache_cleanup"
        if (obstacle := _obstacle(target, status)) is not None:
            raise PersonalMigrationBlockedError(target, obstacle, cache_cleanup=cleanup)
        raw = cast("Mapping[object, object]", yaml.safe_load(content))
        migrated = _build(kind, raw, personal, selected_global)
        payload = config_yaml_bytes(migrated.document)
        try:
            backup = _write_backup(target, content)
            _sync_directory(backup.parent)
        except OSError as error:
            raise PersonalMigrationBlockedError(
                target, "write_failed", type(error).__name__, cache_cleanup=cleanup
            ) from error
        current = _read_regular(target)
        if current is not None and current[1] == content:
            break
    else:
        # The last re-read differed: a file that needs nothing now is left alone, another keeps changing.
        latest = None if current is None else _detect(current[1], target, selected_global, personal=personal)
        if latest is None:
            return None
        raise PersonalMigrationBlockedError(target, "changing", cache_cleanup=latest == "cache_cleanup")
    try:
        write_personal_file(target, payload)
    except OSError as error:
        raise PersonalMigrationBlockedError(
            target, "write_failed", type(error).__name__, cache_cleanup=cleanup
        ) from error
    journal = target.with_name(f"{target.name}.migration.json")
    return PersonalMigration(target, backup, migrated.report, leftover_journal=_exists(journal))
