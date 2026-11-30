"""Authoritative global configuration: selection, strict reading, attachment and locked writes.

Personal credentials and local paths are never merged into project policy; the
only personal values layered over the global file are local overrides of
publication settings, and only when the global file allows them. Older
personal layouts are detected here and migrated by
``cveta2.adapters.config.migration``.
"""

import copy
import os
import secrets
import shlex
import stat
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

import yaml
from pydantic import ValidationError

from cveta2.domain.configuration.models import (
    ConfigurationError,
    CvatIdentity,
    MigrationRequired,
    ProjectConfig,
    ProjectDefinition,
)
from cveta2.domain.configuration.overrides import OVERRIDABLE_PROJECT_FIELDS, LocalOverrides, apply_local_overrides
from cveta2.domain.configuration.project_keys import assign_project_keys
from cveta2.domain.models import ProjectInfo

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
# What only a personal file holds; a file with a project section and none of these is a global configuration.
_PERSONAL_ONLY_KEYS: Final = frozenset(
    {"cache", "image_cache", "network", "upload", "sync_roots", "ignore", "clearml", "global_config", "project_config"}
)
_PERSONAL_ONLY_CVAT_KEYS: Final = frozenset({"username", "password"})
# What `yaml.safe_load` raises for bytes it cannot turn into a document (`ValueError` for a date such as 2024-13-45).
_UNPARSABLE: Final = (yaml.YAMLError, UnicodeError, ValueError, RecursionError)


class GlobalConfigAsPersonalError(ConfigurationError):
    """A global configuration was given where the personal configuration belongs."""


class SharedIdentityMismatchError(ConfigurationError):
    """The personal CVAT host/organization differ from an existing shared file."""


class SharedConfigConflictError(ConfigurationError):
    """Another writer changed the shared policy this save would overwrite."""


class GlobalConfigExistsError(ConfigurationError):
    """The new global file's path is taken; it was not replaced."""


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
            raise ConfigurationError(f"Recursive YAML configuration is unsupported: {path}{_yaml_location(mark)}")
        raise ConfigurationError(f"Configuration mapping keys must be unique strings: {path}{_yaml_location(mark)}")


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
        raise ConfigurationError(f"Cannot read configuration {path}: {type(error).__name__}") from error
    except yaml.YAMLError as error:
        raise ConfigurationError(
            f"Cannot read configuration {path}: {type(error).__name__}{_yaml_error_location(error)}"
        ) from error
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigurationError(f"Configuration must be a mapping: {path}")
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


def _global_shaped(raw: dict[str, object]) -> bool:
    """Tell whether *raw* has a project section and nothing that only a personal file holds."""
    if not (raw.get("projects") or raw.get("datasets")):
        return False
    return not (set(raw) & _PERSONAL_ONLY_KEYS or set(_dict(raw.get("cvat"))) & _PERSONAL_ONLY_CVAT_KEYS)


def _classify(content: bytes) -> LegacyLayout | Literal["global"] | None:
    """Classify a migration candidate as an older layout or, by its shape, as a global configuration.

    The parse is lenient (the last duplicate wins, non-string keys stay), so an old
    file is recognized even with keys the strict reader refuses; such keys alone
    never make a file old.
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
        elif version is None and _mixed_policy(raw):
            candidate = "mixed"
        else:
            return None
    except _UNPARSABLE:
        return None
    # A candidate always holds a key a global file forbids, unless it has the global shape.
    return "global" if _global_shaped(raw) else candidate


def legacy_layout(content: bytes) -> LegacyLayout | None:
    """Recognize an older personal layout, as releases v0.1 to v0.15 wrote it, from the file's bytes alone.

    ``"project_config"`` (v0.13 to v0.15) is the ``project_config`` key in a file
    that is unversioned or ``schema_version: 1``. ``"mixed"`` (v0.1 to v0.12) is an
    unversioned file with per-project entries. A duplicated or non-string key does
    not make a file old on its own: such a file keeps the strict reader's error.
    A file with the shape of a global configuration (``projects`` or ``datasets``
    and nothing only a personal file holds) is never a marker; nor is a file that
    does not parse.
    """
    layout = _classify(content)
    return None if layout == "global" else layout


def require_current_layout(personal: Path) -> None:
    """Refuse an older personal layout with :class:`MigrationRequired`; never rewrite the file.

    A global configuration given as the personal file is refused with
    :class:`GlobalConfigAsPersonalError` instead: migrating it would be wrong.
    """
    try:
        content = personal.read_bytes()
    except OSError:
        return  # the strict reader reports it
    layout = _classify(content)
    if layout == "global":
        raise GlobalConfigAsPersonalError(
            f"Configuration {personal} is a global configuration, not a personal one; "
            f"name the personal configuration with --config or CVETA2_CONFIG "
            f"and the global one with --global-config or CVETA2_GLOBAL_CONFIG"
        )
    if layout is not None:
        raise MigrationRequired(LEGACY_LAYOUT_MESSAGE)


def read_local_overrides(raw: dict[str, object]) -> LocalOverrides:
    """Parse the shape of the personal ``overrides`` section; whether it is allowed is decided later."""
    if "overrides" not in raw:
        return LocalOverrides()
    try:
        return LocalOverrides.model_validate(raw["overrides"])
    except ValidationError as error:
        fields = ", ".join(".".join(str(part) for part in issue["loc"]) for issue in error.errors())
        raise ConfigurationError(f"Некорректный раздел overrides личной конфигурации; поля: {fields}") from error


def validate_personal(raw: dict[str, object]) -> None:
    """Reject shared-owned fields; only the ``overrides`` section may layer over them."""
    if raw.get("schema_version") not in (None, 1):
        raise ConfigurationError("Unsupported personal configuration schema_version")
    if "overrides" in raw:
        if raw.get("schema_version") != 1:
            raise ConfigurationError(
                "Локальные переопределения требуют личного файла со schema_version: 1 "
                "и подключённой общей конфигурацией"
            )
        read_local_overrides(raw)
    cvat = _dict(raw.get("cvat"))
    if raw.get("schema_version") == 1:
        if "project_config" in raw:
            raise MigrationRequired(LEGACY_LAYOUT_MESSAGE)
        if unknown := set(raw) - _PERSONAL_KEYS:
            raise ConfigurationError(
                "Personal configuration contains unsupported/shared sections: " + ", ".join(sorted(unknown))
            )
        cache_projects = _dict(_dict(raw.get("cache")).get("projects"))
        misplaced_cache = any(set(_dict(value)) & _POLICY_KEYS for value in cache_projects.values())
        if _mixed_policy(raw) or misplaced_cache or "host" in cvat or "organization" in cvat:
            raise ConfigurationError("Shared project policy/identity cannot be stored in personal configuration")
        if set(cvat) - {"username", "password", "request_timeout"}:
            raise ConfigurationError("Unknown personal CVAT setting")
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
        raise ConfigurationError("global_config must be a nonempty file path")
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
        raise ConfigurationError(
            "В личном файле schema_version: 1, но общая конфигурация не выбрана (ключ global_config); "
            "подключите её: cveta2 setup --global-config PATH или задайте CVETA2_GLOBAL_CONFIG"
        )
    return selected.expanduser().resolve() if selected is not None else None


def load_global_config(personal_path: Path | None = None, project_path: Path | None = None) -> ProjectConfig:
    """Load the one selected shared file as written, without local overrides."""
    path = project_config_path(personal_path, project_path)
    if path is None:
        raise ConfigurationError(
            "Shared project configuration is not attached; use setup --global-config PATH or CVETA2_GLOBAL_CONFIG"
        )
    return read_global_file(path)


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
    preserve_permissions: bool = False,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
    _private_write(path, content)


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
    require_current_layout(personal_path)
    selected = project_path.expanduser().resolve()
    raw = _attachable(read_config(personal_path, missing_ok=True))
    validate_personal(raw)
    read_global_file(selected)
    return _save_attachment(personal_path, raw, selected)


def attach_existing_project_config(
    personal_path: Path, project_path: Path, *, drop_personal_address: bool = False
) -> Path:
    """Attach an existing shared file from the setup wizard.

    A legacy personal file carries the CVAT host and organization the wizard
    just saved.  When they equal the shared identity they are dropped in the
    same atomic personal write that adds the reference; otherwise the
    attachment is refused.  With *drop_personal_address* they are dropped
    whether or not they match.  The shared file is never rewritten.
    """
    require_current_layout(personal_path)
    selected = project_path.expanduser().resolve()
    raw = _attachable(read_config(personal_path, missing_ok=True))
    shared = read_global_file(selected)
    cvat = dict(_dict(raw.get("cvat")))
    if "host" in cvat or "organization" in cvat:
        try:
            personal_identity = CvatIdentity.model_validate(
                {"host": cvat.get("host"), "organization": cvat.get("organization")}
            )
        except ValidationError:
            personal_identity = None
        if not drop_personal_address and personal_identity != shared.cvat:
            raise SharedIdentityMismatchError(
                f"CVAT host/organization in {personal_path} differ from shared configuration {selected}; "
                "correct them in setup or choose the shared file of that server"
            )
        cvat.pop("host", None)
        cvat.pop("organization", None)
        raw = {**raw, "cvat": cvat}
    validate_personal(raw)
    return _save_attachment(personal_path, raw, selected)


def read_global_file(path: Path) -> ProjectConfig:
    """Read and validate one global file as written; a personal file is never read."""
    config, _ = _read_global_document(path)
    return config


def _read_global_document(path: Path) -> tuple[ProjectConfig, dict[str, object]]:
    """Keep the retired datasets mapping opaque and round-trip it on team-file edits."""
    document = read_config(path)
    retired = {"datasets": document["datasets"]} if "datasets" in document else {}
    try:
        return ProjectConfig.model_validate(document), retired
    except ValidationError as error:
        raise ConfigurationError(_invalid_shared(f"Invalid shared project configuration {path}", error)) from error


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
    except ConfigurationError as error:
        if not (obstacles := _attachment_obstacles(raw)):
            raise
        raise ConfigurationError(
            f"Personal configuration {personal_path} cannot be attached; remove {', '.join(obstacles)}"
        ) from error
    _private_write(personal_path, config_yaml_bytes(raw))
    return selected


def _read_shared_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise ConfigurationError(f"Cannot read configuration {path}: {type(error).__name__}") from error


_LOCK_MODE_HINT = (
    "; the lock file must be readable and writable for everyone who writes the shared configuration: "
    "fix its mode, or remove it while no cveta2 command is writing that configuration"
)


def _check_shared_policy_lock(descriptor: int, lock_path: Path) -> None:
    """Reject links, special files and a lock name replaced while it was opened."""
    opened = os.fstat(descriptor)
    named = lock_path.lstat()
    if (
        not stat.S_ISREG(named.st_mode)
        or not stat.S_ISREG(opened.st_mode)
        or (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino)
    ):
        raise ConfigurationError(f"Shared configuration lock must be a regular nonsymlink file: {lock_path}")


def _open_shared_policy_lock(path: Path, lock_path: Path) -> int:
    """Open a stable regular lock inode, preserving the shared file's group access.

    The shared file's metadata is read first, so a path with no file fails
    before any lock is created: a lock left there would keep its owner-only
    mode for the file created later. A new lock takes the shared file's mode
    and always stays readable and writable for its owner: the lock is opened
    for writing, so the lock of a read-only shared file would otherwise shut
    out every later writer, also after the file is made writable again.
    """
    flags = os.O_RDWR | (os.O_NOFOLLOW if os.name == "posix" else 0)
    shared = path.stat()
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
                os.fchown(descriptor, -1, shared.st_gid)
                os.fchmod(descriptor, stat.S_IMODE(shared.st_mode) | stat.S_IRUSR | stat.S_IWUSR)
    except (OSError, ConfigurationError):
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
        # An older version gave the lock of a read-only shared file a read-only mode: say what to do with it.
        closed = isinstance(error, PermissionError) and os.path.lexists(lock_path)
        raise ConfigurationError(
            f"Cannot open shared configuration lock {lock_path}: {type(error).__name__}"
            + (_LOCK_MODE_HINT if closed else "")
        ) from error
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


_GLOBAL_SETTINGS = frozenset({"local_overrides", "cvat.host", "cvat.organization", "cache_folders"})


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
    (``local_overrides``, ``cvat.host``, ``cvat.organization``, ``cache_folders``) and
    *new_projects* adds definitions. *global_path* writes that file instead of
    the selected one.

    *expected* holds the caller's view of each changed leaf before its edit.
    A leaf another writer has since set to a different value is refused with
    :class:`SharedConfigConflictError`, as is a file replaced during this save.
    """
    unknown = sorted(set(settings or {}) - _GLOBAL_SETTINGS)
    if unknown:
        raise ConfigurationError(f"Неизвестные настройки общей конфигурации: {', '.join(unknown)}")
    path = global_path.expanduser().resolve() if global_path is not None else project_config_path(personal_path)
    if path is None:
        raise ConfigurationError("No shared project configuration is selected")
    with _shared_policy_lock(path):
        return _write_shared_project_fields_locked(
            personal_path,
            path,
            changes,
            expected=expected,
            settings=settings or {},
            new_projects=new_projects or {},
        )


@dataclass(frozen=True)
class DiscoveredProjects:
    """What adding the listed CVAT projects to one global file found and did.

    *path* is the resolved global file. *added* holds the new keys in ascending
    CVAT ID and *present* counts the distinct listed IDs that already had a
    definition. *folders_replaced* tells that ``cache_folders`` was given and
    differed from the file's list, so it was replaced.
    """

    path: Path
    added: tuple[str, ...]
    present: int
    written: bool
    folders_replaced: bool


def add_discovered_projects(
    global_path: Path,
    discovered: Sequence[ProjectInfo],
    *,
    identity: CvatIdentity,
    cache_folders: Sequence[str] | None = None,
) -> DiscoveredProjects:
    """Add a definition for each listed CVAT project the global file has none for.

    The file is re-read under its write lock and the new keys are assigned
    there, so they never collide with a key another writer added. Existing
    definitions, ``local_overrides`` and the address are kept;
    ``cache_folders`` is replaced only when given and different. Nothing is
    written when nothing changes. A file whose address is not *identity* is
    refused with :class:`SharedConfigConflictError`. No personal file is read.
    """
    path = global_path.expanduser().resolve()
    with _shared_policy_lock(path):
        config, retired = _read_global_document(path)
        if config.cvat != identity:
            raise SharedConfigConflictError(
                f"CVAT address of global configuration {path} differs from the address this command listed; "
                "nothing was written. Repeat the command."
            )
        existing = {key: project.id for key, project in config.projects.items()}
        added = assign_project_keys(discovered, existing)
        folders = None if cache_folders is None else list(cache_folders)
        folders_replaced = folders is not None and folders != config.cache_folders
        result = DiscoveredProjects(
            path=path,
            added=tuple(added),
            present=len({project.id for project in discovered} & set(existing.values())),
            written=bool(added) or folders_replaced,
            folders_replaced=folders_replaced,
        )
        if not result.written:
            return result
        document = config.model_dump(mode="json")
        projects = cast("dict[str, object]", document["projects"])
        for key, definition in added.items():
            projects[key] = definition.model_dump(mode="json")
        if folders_replaced:
            document["cache_folders"] = folders
        updated = _validated_change(path, document)
        _check_writable(path)
        _private_write(path, config_yaml_bytes(updated.model_dump() | retired), preserve_permissions=True)
        return result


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
            raise ConfigurationError(f"Проект {key} уже описан в общей конфигурации {path}")
        if definition.id in ids:
            raise ConfigurationError(f"Проект с ID {definition.id} уже описан в общей конфигурации {path}")
        ids.add(definition.id)
        projects[key] = definition.model_dump(mode="json")


def _validated_change(path: Path, document: dict[str, object]) -> ProjectConfig:
    """Validate the changed global document, naming the invalid fields."""
    try:
        return ProjectConfig.model_validate(document)
    except ValidationError as error:
        prefix = f"Общая конфигурация {path} после изменения некорректна"
        raise ConfigurationError(_invalid_shared(prefix, error, "поля")) from error


def _check_writable(path: Path) -> None:
    """Refuse a global file that has no write bit.

    The mode-bit check gives a useful refusal even when an elevated process could
    replace a read-only file through its writable parent directory.
    """
    if path.stat().st_mode & 0o222 == 0:
        raise ConfigurationError(f"Shared project configuration is read-only: {path}")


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
    project_config_path(personal_path, path)
    config, retired = _read_global_document(path)
    document = config.model_dump(mode="json")
    projects = cast("dict[str, object]", document["projects"])
    _add_new_projects(path, config, projects, new_projects)
    keys: dict[str, str] = {}
    for name in changes:
        # A definition added by this same write is changed under its new key.
        key = name if name in new_projects else find_project_key(config, name)
        if key is None:
            raise ConfigurationError(f"Unknown shared project: {name}")
        keys[name] = key
    if expected is not None:
        _check_expected(path, projects, keys, changes, expected)
    for name, fields in changes.items():
        for field, value in fields.items():
            _set_dotted(cast("dict[str, object]", projects[keys[name]]), _segments(field), value)
    for setting, value in settings.items():
        _set_dotted(document, _segments(setting), value)
    updated = _validated_change(path, document)
    _check_writable(path)
    if expected is not None and _read_shared_bytes(path) != original:
        raise SharedConfigConflictError(
            f"Shared configuration {path} changed during this save; reload and repeat the change"
        )
    _private_write(path, config_yaml_bytes(updated.model_dump() | retired), preserve_permissions=True)
    return path


def create_global_config(  # noqa: PLR0913 - the one exclusive creation takes the whole file
    personal_path: Path,
    global_path: Path,
    identity: CvatIdentity,
    *,
    projects: Mapping[str, ProjectDefinition] | None = None,
    cache_folders: Sequence[str] = (),
    drop_personal_address: bool = False,
) -> Path:
    """Create a new team file that allows local overrides, then attach it.

    The file is written whole, with *projects* and *cache_folders* when given.
    The name is claimed exclusively, so an existing file is never replaced
    (:class:`GlobalConfigExistsError`). *drop_personal_address* is passed to
    the attachment.

    When the attachment is refused the new file is removed again, but only
    while the path still names the file this call created. A file another run
    has rewritten since then, for example to add definitions, is left in
    place. A run that attached to the new file without rewriting it keeps a
    reference to a file that is gone; repeating that run creates it again.
    """
    require_current_layout(personal_path)
    global_path = global_path.expanduser().resolve()
    refusal = (
        f"Файл {global_path} уже существует; подключите его: "
        f"cveta2 setup --global-config {shlex.quote(str(global_path))}"
    )
    if global_path.exists():
        raise GlobalConfigExistsError(refusal)
    config = ProjectConfig(
        local_overrides=True, cvat=identity, cache_folders=list(cache_folders), projects=dict(projects or {})
    )
    content = config_yaml_bytes(config.model_dump())
    # The team file takes the umask-default mode; it holds no credentials.
    stage = _stage_bytes(global_path, content, "create", private=False)
    try:
        # The link shares the stage's inode, so this identity is the new file's.
        staged = stage.stat()
        os.link(stage, global_path)
    except FileExistsError as error:
        raise GlobalConfigExistsError(refusal) from error
    finally:
        stage.unlink(missing_ok=True)
    try:
        return attach_existing_project_config(personal_path, global_path, drop_personal_address=drop_personal_address)
    except BaseException:
        with suppress(FileNotFoundError):
            current = global_path.stat()
            if (current.st_dev, current.st_ino) == (staged.st_dev, staged.st_ino):
                global_path.unlink()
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
    require_current_layout(personal_path)
    raw = read_config(personal_path, missing_ok=True)
    raw_global = load_global_config(personal_path, global_path)
    for field in changes:
        head = _segments(field)[0]
        if head not in OVERRIDABLE_PROJECT_FIELDS:
            raise ConfigurationError(
                f"Локально переопределяются только настройки публикации; {head} задаётся в общей конфигурации: "
                "cveta2 setup --global …"
            )
    sets_value = any(value is not None for value in changes.values())
    # Removing stays possible for a project the team has since deleted, so a stale override can be repaired.
    if sets_value and project_key not in raw_global.projects:
        raise ConfigurationError(
            f"Нет описания проекта {project_key} в общей конфигурации; добавьте его: cveta2 setup --global --project …"
        )
    new_raw = copy.deepcopy(raw)
    for field, value in changes.items():
        _set_dotted(new_raw, ("overrides", "projects", project_key, *_segments(field)), value)
    validate_personal(new_raw)
    if sets_value:
        # Refuses a switched-off global file, collisions and incomplete blocks before anything is written.
        apply_local_overrides(raw_global, read_local_overrides(new_raw))
    _private_write(personal_path, config_yaml_bytes(new_raw))
    return personal_path
