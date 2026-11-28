"""Authoritative shared project configuration and reviewed legacy migration.

Personal credentials and local paths are never merged into project policy; the
only personal values layered over the shared file are local overrides of
publication settings, and only when the shared file allows them. The
migration journal records only paths and hashes; secret-bearing stages/backups
are private files, and the shared target is always claimed exclusively.
"""

import copy
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

import yaml
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from cveta2.domain.managed.models import (
    CvatIdentity,
    ManagedError,
    MigrationRequired,
    ProjectConfig,
    ProjectDefinition,
)
from cveta2.domain.managed.overrides import OVERRIDABLE_PROJECT_FIELDS, LocalOverrides, apply_local_overrides

_PERSONAL_KEYS = {
    "schema_version",
    "global_config",
    "overrides",
    "cvat",
    "image_cache",
    "cache",
    "network",
    "upload",
}
_SHARED_KEYS = {"projects", "datasets", "sync_roots", "ignore", "clearml"}
_POLICY_KEYS = {"ignored_prefix", "task_cache_s3"}

LegacyLayout = Literal["mixed", "project_config"]
LEGACY_LAYOUT_MESSAGE: Final = "Personal configuration has an older layout; migrate it: cveta2 setup --migrate-config"


class SharedIdentityMismatchError(ManagedError):
    """The personal CVAT host/organization differ from an existing shared file."""


class SharedConfigConflictError(ManagedError):
    """Another writer changed the shared policy this save would overwrite."""


def _yaml_location(mark: yaml.Mark | None) -> str:
    """Return a one-based ``, line N, column M`` suffix, or nothing without a mark."""
    return "" if mark is None else f", line {mark.line + 1}, column {mark.column + 1}"


def _yaml_error_location(error: yaml.YAMLError) -> str:
    if isinstance(error, yaml.MarkedYAMLError):
        return _yaml_location(error.problem_mark or error.context_mark)
    return ""


def _node_problems(node: yaml.Node, active: set[int]) -> Iterator[tuple[Literal["recursive", "keys"], yaml.Mark]]:
    """Yield each recursive alias and each bad mapping key (duplicate or not a string) with its position.

    A recursive node is not entered again, so the walk always ends.
    """
    if id(node) in active:
        yield "recursive", node.start_mark
        return
    active.add(id(node))
    if isinstance(node, yaml.MappingNode):
        keys: set[str] = set()
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag != "tag:yaml.org,2002:str" or key.value in keys:
                yield "keys", key.start_mark
                continue
            keys.add(key.value)
            yield from _node_problems(value, active)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            yield from _node_problems(item, active)
    active.remove(id(node))


def _check_nodes(node: yaml.Node, active: set[int], path: Path) -> None:
    """Reject duplicate/non-string mapping keys and recursive aliases.

    Diagnostics name the file and position, never the offending key or value.
    """
    for problem, mark in _node_problems(node, active):
        if problem == "recursive":
            raise ManagedError(f"Recursive YAML configuration is unsupported: {path}{_yaml_location(mark)}")
        raise ManagedError(f"Configuration mapping keys must be unique strings: {path}{_yaml_location(mark)}")


def personal_config_path(path: Path | None = None) -> Path:
    """Resolve personal configuration independently of project selection."""
    return (
        path
        if path is not None
        else Path(os.environ.get("CVETA2_CONFIG", str(Path.home() / ".config/cveta2/config.yaml")))
    )


def read_config(path: Path, *, missing_ok: bool = False) -> dict[str, object]:
    """Read a strict YAML mapping without exposing source scalars on failures."""
    try:
        if missing_ok and not path.exists():
            return {}
        content = path.read_bytes()
        node = yaml.compose(content, Loader=yaml.SafeLoader)
        if node is not None:
            _check_nodes(node, set(), path)
        raw: object = yaml.safe_load(content)
    except (OSError, UnicodeError) as error:
        raise ManagedError(f"Cannot read configuration {path}: {type(error).__name__}") from error
    except yaml.YAMLError as error:
        raise ManagedError(
            f"Cannot read configuration {path}: {type(error).__name__}{_yaml_error_location(error)}"
        ) from error
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ManagedError(f"Configuration must be a mapping: {path}")
    return cast("dict[str, object]", raw)


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _mixed_policy(raw: dict[str, object]) -> bool:
    if any(raw.get(key) for key in _SHARED_KEYS):
        return True
    return any(
        any(_dict(value).get(key) is not None for key in _POLICY_KEYS)
        for value in _dict(_dict(raw.get("cache")).get("projects")).values()
    )


def _keys_are_unique_strings(content: bytes) -> bool:
    """Tell whether every mapping key is a unique string; a recursive alias is the strict reader's error."""
    node = yaml.compose(content, Loader=yaml.SafeLoader)
    return node is None or not any(problem == "keys" for problem, _ in _node_problems(node, set()))


def legacy_layout(content: bytes) -> LegacyLayout | None:
    """Recognize an older personal layout from the file's bytes alone.

    ``"project_config"`` (v0.13 to v0.15) is the ``project_config`` key in a file
    that is unversioned or ``schema_version: 1``. ``"mixed"`` (v0.1 to v0.12) is an
    unversioned file with per-project entries or keys the strict reader refuses.
    A file that is a valid global configuration is never a marker.
    """
    try:
        raw: object = yaml.safe_load(content)
        if not isinstance(raw, dict):
            return None
        raw = cast("dict[str, object]", raw)
        version = raw.get("schema_version")
        candidate: LegacyLayout
        if "project_config" in raw and version in (None, 1):
            candidate = "project_config"
        elif version is None and (_mixed_policy(raw) or not _keys_are_unique_strings(content)):
            candidate = "mixed"
        else:
            return None
    except (yaml.YAMLError, UnicodeError):
        return None
    try:
        ProjectConfig.model_validate(raw)
    except (ValidationError, TypeError):
        return candidate
    return None


def require_current_layout(personal: Path) -> None:
    """Refuse an older personal layout with :class:`MigrationRequired`; never rewrite the file."""
    try:
        content = personal.read_bytes()
    except OSError:
        return  # the strict reader reports it
    if legacy_layout(content) is not None:
        raise MigrationRequired(LEGACY_LAYOUT_MESSAGE)


def read_local_overrides(raw: dict[str, object]) -> LocalOverrides:
    """Parse the shape of the personal ``overrides`` section; whether it is allowed is decided later."""
    if "overrides" not in raw:
        return LocalOverrides()
    try:
        return LocalOverrides.model_validate(raw["overrides"])
    except ValidationError as error:
        fields = ", ".join(".".join(str(part) for part in issue["loc"]) for issue in error.errors())
        raise ManagedError(f"Некорректный раздел overrides личной конфигурации; поля: {fields}") from error


def validate_personal(raw: dict[str, object]) -> None:
    """Reject shared-owned fields; only the ``overrides`` section may layer over them."""
    if raw.get("schema_version") not in (None, 1):
        raise ManagedError("Unsupported personal configuration schema_version")
    if "overrides" in raw:
        if raw.get("schema_version") != 1:
            raise ManagedError(
                "Локальные переопределения требуют личного файла со schema_version: 1 "
                "и подключённой общей конфигурацией"
            )
        read_local_overrides(raw)
    cvat = _dict(raw.get("cvat"))
    if raw.get("schema_version") == 1:
        if "project_config" in raw:
            raise MigrationRequired(LEGACY_LAYOUT_MESSAGE)
        if unknown := set(raw) - _PERSONAL_KEYS:
            raise ManagedError(
                "Personal configuration contains unsupported/shared sections: " + ", ".join(sorted(unknown))
            )
        cache_projects = _dict(_dict(raw.get("cache")).get("projects"))
        misplaced_cache = any(set(_dict(value)) & _POLICY_KEYS for value in cache_projects.values())
        if _mixed_policy(raw) or misplaced_cache or "host" in cvat or "organization" in cvat:
            raise ManagedError("Shared project policy/identity cannot be stored in personal configuration")
        if set(cvat) - {"username", "password", "request_timeout"}:
            raise ManagedError("Unknown personal CVAT setting")
    elif _mixed_policy(raw):
        raise MigrationRequired(LEGACY_LAYOUT_MESSAGE)


GLOBAL_CONFIG_ENV = "CVETA2_GLOBAL_CONFIG"


def global_config_from_env() -> Path | None:
    """Select the global file from ``CVETA2_GLOBAL_CONFIG``."""
    value = os.environ.get(GLOBAL_CONFIG_ENV)
    return Path(value) if value else None


def _saved_reference(raw: dict[str, object], personal: Path) -> Path | None:
    saved = raw.get("global_config")
    if saved is None:
        return None
    if not isinstance(saved, str) or not saved.strip():
        raise ManagedError("global_config must be a nonempty file path")
    selected = Path(saved)
    return selected if selected.is_absolute() else personal.parent / selected


def project_config_path(personal_path: Path | None = None, project_path: Path | None = None) -> Path | None:
    """Select one global file; never overlay definitions from multiple files.

    Levels are checked in order and the first one that is set wins: the
    explicit path, then ``CVETA2_GLOBAL_CONFIG``, then the personal key
    ``global_config``.
    """
    personal = personal_config_path(personal_path)
    require_current_layout(personal)
    raw = read_config(personal, missing_ok=True)
    saved = _saved_reference(raw, personal)
    selected = project_path or global_config_from_env() or saved
    validate_personal(raw)
    if raw.get("schema_version") == 1 and selected is None:
        raise ManagedError(
            "В личном файле schema_version: 1, но общая конфигурация не выбрана (ключ global_config); "
            "подключите её: cveta2 setup --global-config PATH или задайте CVETA2_GLOBAL_CONFIG"
        )
    return selected.expanduser().resolve() if selected is not None else None


def load_global_config(personal_path: Path | None = None, project_path: Path | None = None) -> ProjectConfig:
    """Load the one selected shared file as written, without local overrides."""
    path = project_config_path(personal_path, project_path)
    if path is None:
        raise ManagedError(
            "Shared project configuration is not attached; use setup --global-config PATH or CVETA2_GLOBAL_CONFIG"
        )
    try:
        return ProjectConfig.model_validate(read_config(path))
    except ValidationError as error:
        raise ManagedError(_invalid_shared(f"Invalid shared project configuration {path}", error)) from error


def optional_global_config(personal_path: Path | None = None, project_path: Path | None = None) -> ProjectConfig | None:
    """Return the raw shared file, or nothing only when no shared file was selected."""
    return (
        load_global_config(personal_path, project_path)
        if project_config_path(personal_path, project_path) is not None
        else None
    )


def _personal_overrides(personal_path: Path | None) -> LocalOverrides:
    return read_local_overrides(read_config(personal_config_path(personal_path), missing_ok=True))


def load_project_config(personal_path: Path | None = None, project_path: Path | None = None) -> ProjectConfig:
    """Load the effective configuration: the selected shared file plus allowed local overrides."""
    return apply_local_overrides(load_global_config(personal_path, project_path), _personal_overrides(personal_path))


def optional_project_config(
    personal_path: Path | None = None, project_path: Path | None = None
) -> ProjectConfig | None:
    """Return the effective configuration, or nothing only when no shared file was selected."""
    config = optional_global_config(personal_path, project_path)
    return None if config is None else apply_local_overrides(config, _personal_overrides(personal_path))


def config_yaml_bytes(data: dict[str, object]) -> bytes:
    """Encode hand-editable YAML in insertion order with literal Unicode."""
    return yaml.safe_dump(data, encoding="utf-8", allow_unicode=True, sort_keys=False)


def _stage_bytes(path: Path, content: bytes, purpose: str, *, private: bool = True) -> Path:
    """Create an exclusively claimed stage beside its destination.

    Stages are owner-only unless *private* is False: a shared team file is
    created through its stage, so that stage takes the umask-default mode.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        temporary = path.with_name(f".{path.name}.{purpose}-{secrets.token_hex(8)}")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o666)
        except FileExistsError:
            continue
        break
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        # A full disk may surface only on flush/close; never leave a partial stage.
        temporary.unlink(missing_ok=True)
        raise
    return temporary


def _private_write(
    path: Path,
    content: bytes,
    *,
    replace: bool = False,
    preserve_permissions: bool = False,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not replace:
        # Claim the name exclusively, then fill it by atomic replacement: an
        # interrupted write leaves at worst an empty file, never partial bytes.
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        try:
            claimed = _stage_bytes(path, content, "claim")
            try:
                claimed.replace(path)
            finally:
                claimed.unlink(missing_ok=True)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return
    metadata = path.stat() if preserve_permissions else None
    temporary = _stage_bytes(path, content, "replace")
    try:
        if metadata is not None:
            # Atomic replacement must retain the shared group as well as its
            # access bits; the temporary otherwise inherits the writer's group.
            if os.name != "nt":
                os.chown(temporary, -1, metadata.st_gid)
            temporary.chmod(stat.S_IMODE(metadata.st_mode))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_personal_file(path: Path, content: bytes) -> None:
    """Replace a credential-bearing personal file atomically with owner-only access.

    A failed write leaves the previous file untouched: the bytes go to a private
    stage beside the destination first and only a complete stage replaces it.
    """
    _private_write(path, content, replace=True)


def _is_empty(value: object) -> bool:
    return value is None or (isinstance(value, str | list | dict) and not value)


def _attachable(raw: dict[str, object]) -> dict[str, object]:
    """Drop what is empty and so owns nothing: legacy sections, an empty address, an emptied ``cvat``."""
    kept = {key: value for key, value in raw.items() if key not in _SHARED_KEYS or not _is_empty(value)}
    if isinstance(kept.get("cvat"), dict):
        cvat = {
            key: value
            for key, value in _dict(kept["cvat"]).items()
            if key not in ("host", "organization") or value not in (None, "")
        }
        if cvat:
            kept["cvat"] = cvat
        else:
            del kept["cvat"]
    return kept


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _attachment_obstacles(raw: dict[str, object]) -> list[str]:
    """List what must be removed before attaching, by count and fixed key name only."""
    obstacles: list[str] = []
    if unknown := len(set(raw) - _PERSONAL_KEYS):
        obstacles.append(_plural(unknown, "unknown top-level section"))
    cvat = _dict(raw.get("cvat"))
    if "host" in cvat or "organization" in cvat:
        obstacles.append("cvat.host/cvat.organization")
    if settings := len(set(cvat) - {"host", "organization", "username", "password", "request_timeout"}):
        obstacles.append(_plural(settings, "unknown cvat setting"))
    return obstacles


def attach_project_config(personal_path: Path, project_path: Path) -> Path:
    """Validate and save an absolute reference without changing shared bytes."""
    selected = project_path.expanduser().resolve()
    raw = _attachable(read_config(personal_path, missing_ok=True))
    validate_personal(raw)
    _validated_shared_file(selected)
    return _save_attachment(personal_path, raw, selected)


def attach_existing_project_config(personal_path: Path, project_path: Path) -> Path:
    """Attach an existing shared file from the setup wizard.

    A legacy personal file carries the CVAT host and organization the wizard
    just saved.  When they equal the shared identity they are dropped in the
    same atomic personal write that adds the reference; otherwise the
    attachment is refused.  The shared file is never rewritten.
    """
    selected = project_path.expanduser().resolve()
    raw = _attachable(read_config(personal_path, missing_ok=True))
    shared = _validated_shared_file(selected)
    cvat = dict(_dict(raw.get("cvat")))
    if "host" in cvat or "organization" in cvat:
        try:
            personal_identity = CvatIdentity.model_validate(
                {"host": cvat.get("host"), "organization": cvat.get("organization")}
            )
        except ValidationError:
            personal_identity = None
        if personal_identity != shared.cvat:
            raise SharedIdentityMismatchError(
                f"CVAT host/organization in {personal_path} differ from shared configuration {selected}; "
                "correct them in setup or choose the shared file of that server"
            )
        cvat.pop("host", None)
        cvat.pop("organization", None)
        raw = {**raw, "cvat": cvat}
    validate_personal(raw)
    return _save_attachment(personal_path, raw, selected)


def _validated_shared_file(selected: Path) -> ProjectConfig:
    try:
        return ProjectConfig.model_validate(read_config(selected))
    except ValidationError as error:
        raise ManagedError(_invalid_shared(f"Invalid shared project configuration {selected}", error)) from error


def _invalid_shared(prefix: str, error: ValidationError, fields_label: str = "fields") -> str:
    """Name the invalid fields, or the reason of a rule that names no field."""
    issues = error.errors()
    fields = ", ".join(".".join(str(part) for part in issue["loc"]) for issue in issues if issue["loc"])
    if not fields:
        # A model-level rule, such as the destination-pair collision, names no field.
        return f"{prefix}: {issues[0]['msg']}"
    return f"{prefix}; {fields_label}: {fields}"


def _save_attachment(personal_path: Path, raw: dict[str, object], selected: Path) -> Path:
    """Write the versioned personal file that references *selected*."""
    raw = {**raw, "schema_version": 1, "global_config": str(selected)}
    try:
        validate_personal(raw)
    except MigrationRequired:
        raise
    except ManagedError as error:
        if not (obstacles := _attachment_obstacles(raw)):
            raise
        raise ManagedError(
            f"Personal configuration {personal_path} cannot be attached; remove {', '.join(obstacles)}"
        ) from error
    _private_write(personal_path, config_yaml_bytes(raw), replace=True)
    return selected


def _same_shared(path: Path, document: dict[str, object]) -> bool:
    """Compare an existing shared file with a proposed document by meaning.

    A hand-written file may omit null defaults or differ in formatting; only
    an unvalidatable side falls back to comparing the raw mappings.
    """
    existing = read_config(path)
    try:
        return ProjectConfig.model_validate(existing) == ProjectConfig.model_validate(document)
    except ValidationError:
        return existing == document


def _read_shared_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise ManagedError(f"Cannot read configuration {path}: {type(error).__name__}") from error


def _check_shared_policy_lock(descriptor: int, lock_path: Path) -> None:
    """Reject links, special files and a lock name replaced while it was opened."""
    opened = os.fstat(descriptor)
    named = lock_path.lstat()
    if (
        not stat.S_ISREG(named.st_mode)
        or not stat.S_ISREG(opened.st_mode)
        or (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino)
    ):
        raise ManagedError(f"Shared configuration lock must be a regular nonsymlink file: {lock_path}")


def _open_shared_policy_lock(path: Path, lock_path: Path) -> int:
    """Open a stable regular lock inode, preserving the shared file's group access."""
    flags = os.O_RDWR | (os.O_NOFOLLOW if os.name == "posix" else 0)
    created = False
    try:
        descriptor = os.open(lock_path, flags | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
    except FileExistsError:
        descriptor = os.open(lock_path, flags)
    try:
        _check_shared_policy_lock(descriptor, lock_path)
        if created:
            os.write(descriptor, b"0")
            if os.name == "posix":
                shared = path.stat()
                os.fchown(descriptor, -1, shared.st_gid)
                os.fchmod(descriptor, stat.S_IMODE(shared.st_mode))
    except (OSError, ManagedError):
        os.close(descriptor)
        raise
    else:
        return descriptor


@contextmanager
def _shared_policy_lock(path: Path) -> Iterator[None]:
    """Hold a nonblocking OS lock; process termination releases it automatically.

    The sibling inode stays in place, because unlinking it would allow two
    writers to lock different files. Only the open descriptor owns the hold.
    """
    lock_path = path.with_name(f".{path.name}.lock")
    try:
        descriptor = _open_shared_policy_lock(path, lock_path)
    except OSError as error:
        raise ManagedError(f"Cannot open shared configuration lock {lock_path}: {type(error).__name__}") from error
    try:
        try:
            if sys.platform == "win32":
                import msvcrt  # noqa: PLC0415 - platform-specific standard-library locking

                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl  # noqa: PLC0415 - platform-specific standard-library locking

                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SharedConfigConflictError(
                f"Cannot lock shared configuration {path}; another writer may be active. Retry the change."
            ) from error
        yield
    finally:
        os.close(descriptor)


_PROJECT_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_GLOBAL_SETTINGS = frozenset({"local_overrides", "cvat.host", "cvat.organization"})


def project_key_for(name: str, project_id: int) -> str:
    """Key a project by its CVAT name when that is a safe identifier, else by its ID."""
    return name if _PROJECT_KEY.fullmatch(name) else f"project-{project_id}"


def find_project_key(config: ProjectConfig, spec: str) -> str | None:
    """Find an offline configuration key or CVAT ID."""
    if spec in config.projects:
        return spec
    return config.key_for_id(int(spec)) if spec.isascii() and spec.isdecimal() else None


def _get_dotted(mapping: dict[str, object], path: tuple[str, ...]) -> object:
    """Return the value at *path*, or ``None`` when any segment is absent."""
    value: object = mapping
    for segment in path:
        value = _dict(value).get(segment)
    return value


def _set_dotted(mapping: dict[str, object], path: tuple[str, ...], value: object) -> None:
    """Set the leaf at *path*; ``None`` removes it and prunes the parents it leaves empty."""
    head, *rest = path
    if not rest:
        if value is None:
            mapping.pop(head, None)
        else:
            mapping[head] = value
        return
    child = mapping.get(head)
    if not isinstance(child, dict):
        if value is None:
            return
        child = {}
        mapping[head] = child
    _set_dotted(cast("dict[str, object]", child), tuple(rest), value)
    if value is None and not child:
        mapping.pop(head)


def _segments(path: str) -> tuple[str, ...]:
    return tuple(path.split("."))


def write_shared_project_fields(  # noqa: PLR0913 - every write to the global file passes through one locked save
    personal_path: Path,
    changes: dict[str, dict[str, object]],
    *,
    expected: dict[str, dict[str, object]] | None = None,
    settings: dict[str, object] | None = None,
    new_projects: dict[str, ProjectDefinition] | None = None,
    global_path: Path | None = None,
) -> Path:
    """Explicit policy writers update shared fields; no personal shadow copies.

    *changes* maps a project (configuration key or decimal ID) to dotted field paths
    inside its definition, such as ``publication.clearml.dataset``; ``None``
    removes a leaf so its default applies. *settings* sets top-level values
    (``local_overrides``, ``cvat.host``, ``cvat.organization``) and
    *new_projects* adds definitions. *global_path* writes that file instead of
    the selected one.

    *expected* holds the caller's view of each changed leaf before its edit.
    A leaf another writer has since set to a different value is refused with
    :class:`SharedConfigConflictError`, as is a file replaced during this save.
    """
    unknown = sorted(set(settings or {}) - _GLOBAL_SETTINGS)
    if unknown:
        raise ManagedError(f"Неизвестные настройки общей конфигурации: {', '.join(unknown)}")
    path = global_path.expanduser().resolve() if global_path is not None else project_config_path(personal_path)
    if path is None:
        raise ManagedError("No shared project configuration is selected")
    with _shared_policy_lock(path):
        return _write_shared_project_fields_locked(
            personal_path,
            path,
            changes,
            expected=expected,
            settings=settings or {},
            new_projects=new_projects or {},
        )


def _check_expected(
    path: Path,
    projects: dict[str, object],
    keys: dict[str, str],
    changes: dict[str, dict[str, object]],
    expected: dict[str, dict[str, object]],
) -> None:
    """Refuse a leaf another writer changed since the caller loaded it."""
    for name, fields in changes.items():
        for field, value in fields.items():
            current = _get_dotted(_dict(projects[keys[name]]), _segments(field))
            if current not in (expected[name][field], value):
                raise SharedConfigConflictError(
                    f"Shared configuration {path} changed since it was loaded: project {name!r}, field {field}; "
                    "reload and repeat the change"
                )


def _add_new_projects(
    path: Path, config: ProjectConfig, projects: dict[str, object], new_projects: dict[str, ProjectDefinition]
) -> None:
    """Add definitions whose key and CVAT ID are both new to the global file."""
    ids = {project.id for project in config.projects.values()}
    for key, definition in new_projects.items():
        if key in projects:
            raise ManagedError(f"Проект {key} уже описан в общей конфигурации {path}")
        if definition.id in ids:
            raise ManagedError(f"Проект с ID {definition.id} уже описан в общей конфигурации {path}")
        ids.add(definition.id)
        projects[key] = definition.model_dump(mode="json")


def _validated_change(path: Path, document: dict[str, object]) -> ProjectConfig:
    """Validate the changed global document, naming the invalid fields."""
    try:
        return ProjectConfig.model_validate(document)
    except ValidationError as error:
        prefix = f"Общая конфигурация {path} после изменения некорректна"
        raise ManagedError(_invalid_shared(prefix, error, "поля")) from error


def _write_shared_project_fields_locked(  # noqa: PLR0913 - the locked half of write_shared_project_fields
    personal_path: Path,
    path: Path,
    changes: dict[str, dict[str, object]],
    *,
    expected: dict[str, dict[str, object]] | None,
    settings: dict[str, object],
    new_projects: dict[str, ProjectDefinition],
) -> Path:
    """Read, merge and replace while cooperating policy writers are excluded."""
    original = _read_shared_bytes(path)
    # The raw file is the baseline: a local override must never reach the team file.
    config = load_global_config(personal_path, path)
    document = config.model_dump(mode="json")
    projects = cast("dict[str, object]", document["projects"])
    _add_new_projects(path, config, projects, new_projects)
    keys: dict[str, str] = {}
    for name in changes:
        # A definition added by this same write is changed under its new key.
        key = name if name in new_projects else find_project_key(config, name)
        if key is None:
            raise ManagedError(f"Unknown shared project: {name}")
        keys[name] = key
    if expected is not None:
        _check_expected(path, projects, keys, changes, expected)
    for name, fields in changes.items():
        for field, value in fields.items():
            _set_dotted(cast("dict[str, object]", projects[keys[name]]), _segments(field), value)
    for setting, value in settings.items():
        _set_dotted(document, _segments(setting), value)
    updated = _validated_change(path, document)
    # Mode-bit check gives a useful refusal even when an elevated process could
    # replace a read-only file through its writable parent directory.
    if path.stat().st_mode & 0o222 == 0:
        raise ManagedError(f"Shared project configuration is read-only: {path}")
    if expected is not None and _read_shared_bytes(path) != original:
        raise SharedConfigConflictError(
            f"Shared configuration {path} changed during this save; reload and repeat the change"
        )
    _private_write(path, config_yaml_bytes(updated.model_dump()), replace=True, preserve_permissions=True)
    return path


def create_global_config(personal_path: Path, global_path: Path, identity: CvatIdentity) -> Path:
    """Create a new team file that allows local overrides, then attach it.

    The name is claimed exclusively, so an existing file is never replaced;
    when the attachment is refused the new file is removed again.
    """
    global_path = global_path.expanduser().resolve()
    refusal = (
        f"Файл {global_path} уже существует; подключите его: "
        f"cveta2 setup --global-config {shlex.quote(str(global_path))}"
    )
    if global_path.exists():
        raise ManagedError(refusal)
    content = config_yaml_bytes(ProjectConfig(local_overrides=True, cvat=identity).model_dump())
    # The team file takes the umask-default mode; it holds no credentials.
    stage = _stage_bytes(global_path, content, "create", private=False)
    try:
        os.link(stage, global_path)
    except FileExistsError as error:
        raise ManagedError(refusal) from error
    finally:
        stage.unlink(missing_ok=True)
    try:
        return attach_existing_project_config(personal_path, global_path)
    except BaseException:
        global_path.unlink(missing_ok=True)
        raise


def write_local_overrides(
    personal_path: Path,
    project_key: str,
    changes: dict[str, object],
    *,
    global_path: Path | None = None,
) -> Path:
    """Set or remove the user's own overrides of one project's publication settings.

    *changes* maps dotted paths under ``overrides.projects.<project_key>`` to
    values; ``None`` removes a leaf and prunes the parents it leaves empty.
    Setting a value is refused unless the global file allows overrides and the
    result merges into a valid configuration. Removing only is always allowed,
    so a user can clean up overrides the global file does not accept.
    """
    raw = read_config(personal_path, missing_ok=True)
    raw_global = load_global_config(personal_path, global_path)
    for field in changes:
        head = _segments(field)[0]
        if head not in OVERRIDABLE_PROJECT_FIELDS:
            raise ManagedError(
                f"Локально переопределяются только настройки публикации; {head} задаётся в общей конфигурации: "
                "cveta2 setup --global …"
            )
    sets_value = any(value is not None for value in changes.values())
    # Removing stays possible for a project the team has since deleted, so a stale override can be repaired.
    if sets_value and project_key not in raw_global.projects:
        raise ManagedError(
            f"Нет описания проекта {project_key} в общей конфигурации; добавьте его: cveta2 setup --global --project …"
        )
    new_raw = copy.deepcopy(raw)
    for field, value in changes.items():
        _set_dotted(new_raw, ("overrides", "projects", project_key, *_segments(field)), value)
    validate_personal(new_raw)
    if sets_value:
        # Refuses a switched-off global file, collisions and incomplete blocks before anything is written.
        apply_local_overrides(raw_global, read_local_overrides(new_raw))
    _private_write(personal_path, config_yaml_bytes(new_raw), replace=True)
    return personal_path


@dataclass(frozen=True)
class MigrationProposal:
    """Concrete reviewed documents and source fingerprint, before any writes."""

    personal_path: Path
    shared_path: Path
    original_hash: str
    personal: dict[str, object]
    shared: dict[str, object]
    unresolved: tuple[str, ...]

    def preview(self) -> dict[str, object]:
        """Expose destination/ownership without ever printing credentials."""
        personal = dict(self.personal)
        cvat = _dict(personal.get("cvat"))
        personal["cvat"] = {
            key: "<redacted>" if key in {"username", "password"} else value for key, value in cvat.items()
        }
        return {
            "personal_path": str(self.personal_path),
            "shared_path": str(self.shared_path),
            "personal": personal,
            "shared": self.shared,
            "unresolved": list(self.unresolved),
        }


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _cached_projects(personal_path: Path, organization: object) -> dict[str, list[int]]:
    raw = read_config(personal_path.parent / "projects.yaml", missing_ok=True)
    result: dict[str, list[int]] = {}
    organizations = raw.get("organizations")
    if not isinstance(organizations, list):
        return result
    for item in organizations:
        entry = _dict(item)
        if entry.get("slug", "") != (organization or ""):
            continue
        projects = entry.get("projects")
        if isinstance(projects, list):
            for value in projects:
                project = _dict(value)
                if isinstance(project.get("name"), str) and isinstance(project.get("id"), int):
                    result.setdefault(str(project["name"]), []).append(cast("int", project["id"]))
    return result


def _migration_projects(
    raw: dict[str, object], cached: dict[str, list[int]], unresolved: list[str]
) -> dict[str, object]:
    """Move only projects whose identity is supported by the discovery cache."""
    cache = _dict(raw.get("cache"))
    sync = _dict(raw.get("sync_roots"))
    ignores = _dict(raw.get("ignore"))
    cache_projects = _dict(cache.get("projects"))
    names = set(sync) | set(ignores) | set(cache_projects) | set(cached)
    projects: dict[str, object] = {}
    for name in sorted(names):
        ids = set(cached.get(name, []))
        if len(ids) != 1:
            unresolved.append(f"Project {name!r} requires an unambiguous cached CVAT identity")
            continue
        project_id = ids.pop()
        key = project_key_for(name, project_id)
        if key in projects:
            unresolved.append(
                f"Project key collision for {name!r}: {key!r}; review the legacy identities before migration"
            )
            continue
        policies = _dict(cache_projects.get(name))
        entries = ignores.get(name, [])
        ignore_rows: list[dict[str, JsonValue]] = []
        if isinstance(entries, list):
            for value in entries:
                if isinstance(value, int) and not isinstance(value, bool):
                    ignore_rows.append({"id": value, "name": ""})
                elif isinstance(value, str) and value.strip().isdigit():
                    ignore_rows.append({"id": int(value), "name": ""})
                elif isinstance(value, dict):
                    try:
                        ignore_rows.append(
                            {
                                "id": int(value["id"]),
                                "name": str(value.get("name", "")),
                                "description": str(value.get("description", "")),
                                "silent": bool(value.get("silent")),
                            }
                        )
                    except (KeyError, TypeError, ValueError):
                        unresolved.append(f"Invalid ignored-task record for {name!r}")
                else:
                    unresolved.append(f"Unclassified ignored-task record for {name!r}")
        projects[key] = {
            "id": project_id,
            # Legacy readers treat a blank value as "not configured".
            "sync_root": sync.get(name) or None,
            "ignore": ignore_rows,
            **{field: policies.get(field) or None for field in _POLICY_KEYS},
        }
    return projects


def _unknown_legacy_fields(raw: dict[str, object]) -> list[str]:
    """Report unsupported nested fields instead of discarding their values."""
    paths = [
        f"cvat.{key}"
        for key in set(_dict(raw.get("cvat"))) - {"host", "organization", "username", "password", "request_timeout"}
    ]
    cache = _dict(raw.get("cache"))
    paths.extend(f"cache.{key}" for key in set(cache) - {"images_root", "tasks_root", "projects"})
    for name, fields in _dict(cache.get("projects")).items():
        paths.extend(
            f"cache.projects.{name}.{key}"
            for key in set(_dict(fields)) - {"images_root", "tasks_root", "ignored_prefix", "task_cache_s3"}
        )
    return sorted(paths)


def _migrate_cache_bindings[T](values: dict[str, T], keys: dict[str, str], unresolved: list[str]) -> dict[str, T]:
    """Re-key known project paths without merging two local bindings."""
    migrated = {keys.get(name, name): value for name, value in values.items()}
    if len(migrated) != len(values):
        unresolved.append("Colliding cache keys: review the local directory bindings before migration")
        return values
    return migrated


def migration_proposal(personal_path: Path, project_path: Path | None = None) -> MigrationProposal:
    """Split known legacy fields without inventing project identities."""
    personal_path = personal_path.expanduser().resolve()
    original = personal_path.read_bytes()
    raw = read_config(personal_path)
    if raw.get("schema_version") == 1:
        selected = project_config_path(personal_path, project_path)
        if selected is None:
            raise ManagedError("Versioned personal configuration has no shared reference")
        return MigrationProposal(
            personal_path,
            selected,
            _digest(original),
            raw,
            load_global_config(personal_path, selected).model_dump(),
            (),
        )
    cvat = _dict(raw.get("cvat"))
    unresolved = [f"Unclassified legacy field remains in backup: {field}" for field in _unknown_legacy_fields(raw)]
    host = cvat.get("host") or os.environ.get("CVAT_HOST")
    if not isinstance(host, str) or not host:
        unresolved.append("CVAT host is missing")
        host = "http://unresolved.invalid"
    organization = cvat.get("organization")
    cached = _cached_projects(personal_path, organization)
    projects = _migration_projects(raw, cached, unresolved)
    keys = {name: project_key_for(name, ids[0]) for name, ids in cached.items() if len(set(ids)) == 1}
    cache = _dict(raw.get("cache"))
    cache_projects = _dict(cache.get("projects"))
    known = {
        "cvat",
        "cache",
        "image_cache",
        "sync_roots",
        "ignore",
        "network",
        "upload",
        "global_config",
    }
    unknown = set(raw) - known
    if unknown:
        unresolved.append("Unclassified legacy sections remain only in backup: " + ", ".join(sorted(unknown)))
    personal = {key: value for key, value in raw.items() if key in {"image_cache", "network", "upload"}}
    if isinstance(personal.get("image_cache"), dict):
        personal["image_cache"] = _migrate_cache_bindings(_dict(raw["image_cache"]), keys, unresolved)
    personal["cvat"] = {key: value for key, value in cvat.items() if key in {"username", "password", "request_timeout"}}
    local_cache = {key: value for key, value in cache.items() if key in {"images_root", "tasks_root"}}
    local_projects = {
        name: {key: value for key, value in _dict(fields).items() if key in {"images_root", "tasks_root"}}
        for name, fields in cache_projects.items()
    }
    local_cache["projects"] = _migrate_cache_bindings(
        {name: fields for name, fields in local_projects.items() if fields}, keys, unresolved
    )
    if local_cache:
        personal["cache"] = local_cache
    shared_path = (project_path or personal_path.with_name("project-config.yaml")).expanduser().resolve()
    personal.update(schema_version=1, global_config=str(shared_path))
    shared: dict[str, object] = {
        "schema_version": 1,
        "cvat": {"host": host, "organization": organization},
        "projects": projects,
        "datasets": {},
    }
    if not unresolved:
        try:
            shared = ProjectConfig.model_validate(shared).model_dump()
        except ValidationError as error:
            unresolved.extend(
                "Invalid shared value requires review: " + ".".join(str(part) for part in issue["loc"])
                for issue in error.errors()
            )
    if shared_path.exists() and not _same_shared(shared_path, shared):
        unresolved.append("Existing shared configuration differs; reconcile it explicitly before migration")
    return MigrationProposal(
        personal_path,
        shared_path,
        _digest(original),
        personal,
        shared,
        tuple(unresolved),
    )


def _journal_path(personal_path: Path) -> Path:
    return personal_path.with_name(f"{personal_path.name}.migration.json")


class _MigrationJournal(BaseModel):
    """Paths and hashes of one approved activation; never file contents."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    shared_path: Path
    staged_shared: Path
    staged_personal: Path
    shared_hash: str
    personal_hash: str
    original_hash: str


def _journal_recovery_hint(journal_path: Path, personal_path: Path) -> str:
    return (
        f"check {personal_path} and the shared file (restore the personal file from its .bak backup "
        f"if it is damaged), then delete {journal_path} and run setup --migrate-config again"
    )


def _read_journal(journal_path: Path, personal_path: Path) -> _MigrationJournal:
    """Parse the journal, turning damaged content into an actionable error."""
    try:
        return _MigrationJournal.model_validate_json(journal_path.read_bytes())
    except (OSError, ValidationError) as error:
        raise ManagedError(
            f"Migration journal {journal_path} is unreadable or damaged ({type(error).__name__}); "
            f"{_journal_recovery_hint(journal_path, personal_path)}"
        ) from error


def _read_stage(stage: Path, journal_path: Path, personal_path: Path) -> bytes:
    try:
        return stage.read_bytes()
    except FileNotFoundError as error:
        raise ManagedError(
            f"Migration journal {journal_path} references a missing stage {stage}; "
            f"{_journal_recovery_hint(journal_path, personal_path)}"
        ) from error


def recover_migration(personal_path: Path) -> bool:
    """Complete a previously approved activation using verified staged bytes."""
    journal_path = _journal_path(personal_path)
    if not journal_path.exists():
        return False
    journal = _read_journal(journal_path, personal_path)
    shared = journal.shared_path
    staged_shared = journal.staged_shared
    staged_personal = journal.staged_personal
    if shared.exists():
        if _digest(shared.read_bytes()) != journal.shared_hash:
            raise ManagedError("Migration recovery found a conflicting shared file")
    else:
        if _digest(_read_stage(staged_shared, journal_path, personal_path)) != journal.shared_hash:
            raise ManagedError("Migration shared stage changed")
        os.link(staged_shared, shared)
    current_hash = _digest(personal_path.read_bytes())
    if current_hash != journal.personal_hash:
        if current_hash != journal.original_hash:
            raise ManagedError("Personal configuration changed during migration recovery")
        if _digest(_read_stage(staged_personal, journal_path, personal_path)) != journal.personal_hash:
            raise ManagedError("Migration personal stage changed")
        staged_personal.replace(personal_path)
    staged_personal.unlink(missing_ok=True)
    staged_shared.unlink(missing_ok=True)
    journal_path.unlink()
    return True


def _claim_migration_journal(proposal: MigrationProposal, personal_bytes: bytes, shared_bytes: bytes) -> None:
    """Claim one approved transaction without replacing another writer's journal."""
    staged_personal = _stage_bytes(proposal.personal_path, personal_bytes, "migration")
    try:
        # The shared stage becomes the team file through a hard link, so it
        # takes the umask-default mode; the personal stage holds credentials.
        staged_shared = _stage_bytes(proposal.shared_path, shared_bytes, "migration", private=False)
    except OSError:
        staged_personal.unlink(missing_ok=True)
        raise
    journal = {
        "shared_path": str(proposal.shared_path),
        "staged_shared": str(staged_shared),
        "staged_personal": str(staged_personal),
        "shared_hash": _digest(shared_bytes),
        "personal_hash": _digest(personal_bytes),
        "original_hash": proposal.original_hash,
    }
    try:
        _private_write(_journal_path(proposal.personal_path), json.dumps(journal).encode())
    except FileExistsError as error:
        staged_personal.unlink(missing_ok=True)
        staged_shared.unlink(missing_ok=True)
        raise ManagedError("Another approved migration is active; run setup --migrate-config again") from error
    except OSError:
        staged_personal.unlink(missing_ok=True)
        staged_shared.unlink(missing_ok=True)
        raise


def activate_migration(proposal: MigrationProposal) -> Path:
    """Activate only the exact approved proposal, retaining a private backup."""
    if proposal.unresolved:
        raise ManagedError("Migration has unresolved settings: " + "; ".join(proposal.unresolved))
    if recover_migration(proposal.personal_path):
        return proposal.shared_path
    original = proposal.personal_path.read_bytes()
    if _digest(original) != proposal.original_hash:
        raise ManagedError("Configuration changed after migration preview; review again")
    validate_personal(proposal.personal)
    ProjectConfig.model_validate(proposal.shared)
    shared_bytes, personal_bytes = (
        config_yaml_bytes(proposal.shared),
        config_yaml_bytes(proposal.personal),
    )
    if proposal.shared_path.exists() and proposal.shared_path.read_bytes() != shared_bytes:
        # Compare semantics as a pre-existing human file may use other formatting.
        if not _same_shared(proposal.shared_path, proposal.shared):
            raise ManagedError("Existing shared file differs; it will not be overwritten")
        shared_bytes = proposal.shared_path.read_bytes()
    if proposal.personal == read_config(proposal.personal_path):
        return proposal.shared_path
    backup = proposal.personal_path.with_name(f"{proposal.personal_path.name}.pre-v1-{proposal.original_hash[:12]}.bak")
    if backup.exists():
        if backup.read_bytes() != original:
            raise ManagedError("Migration backup conflicts")
    else:
        _private_write(backup, original)
    _claim_migration_journal(proposal, personal_bytes, shared_bytes)
    recover_migration(proposal.personal_path)
    return proposal.shared_path
