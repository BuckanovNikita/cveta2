"""One-way migration of an older personal configuration: a fixed keep-list, a private backup and one atomic replace.

Never touches a global configuration.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ValidationError

from cveta2.adapters.config.settings import CacheConfig, CvatConfig, NetworkConfig, UploadConfig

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


def build_migrated(raw: Mapping[object, object], *, global_config: str | None) -> MigratedPersonal:
    """Build a current personal mapping from an older one.

    ``global_config`` is the reference to write, chosen by the caller; ``None`` builds a standalone file.
    """
    attached = global_config is not None
    document: dict[str, object] = {}
    if attached:
        document["schema_version"] = _SCHEMA_VERSION
        document["global_config"] = global_config
    kept: list[str] = []
    invalid: list[str] = []
    for section, model, keys in _KEPT:
        body = raw.get(section)
        if body is None:
            continue
        if not isinstance(body, Mapping):
            invalid.append(section)
            continue
        written, rejected = _build_section(body, section, model, keys, attached=attached)
        invalid.extend(rejected)
        if written:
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
    )
    return MigratedPersonal(document=document, report=report)
