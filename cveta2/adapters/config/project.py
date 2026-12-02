"""Authoritative global configuration: selection, strict reading, attachment and locked writes."""

import os
import secrets
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast

import yaml
from pydantic import ValidationError

from cveta2.domain.configuration.models import (
    ConfigurationError,
    MigrationRequired,
    ProjectConfig,
    ProjectDefinition,
)

if TYPE_CHECKING:
    from cveta2.application.ports.client import CvatConnectionSettings


PERSONAL_SCHEMA_VERSION: Final = 2
LEGACY_LAYOUT_MESSAGE: Final = "Personal configuration needs an upgrade. Run cveta2 setup."
# What only a personal file holds; a file with a project section and none of these is a global configuration.
_PERSONAL_ONLY_KEYS: Final = frozenset(
    {"cache", "image_cache", "network", "upload", "sync_roots", "ignore", "clearml", "global_config", "project_config"}
)
_PERSONAL_ONLY_CVAT_KEYS: Final = frozenset({"username", "password"})


class GlobalConfigAsPersonalError(ConfigurationError):
    """A global configuration was given where the personal configuration belongs."""


class SharedConfigConflictError(ConfigurationError):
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
            raise ConfigurationError(f"Recursive YAML configuration is unsupported: {path}{_yaml_location(mark)}")
        raise _AmbiguousYamlKeysError(
            f"Configuration mapping keys must be unique strings: {path}{_yaml_location(mark)}"
        )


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
    except OSError as error:
        raise ConfigurationError(f"Cannot read configuration {path}: {type(error).__name__}") from error
    return parse_config(content, path)


class _AmbiguousYamlKeysError(ConfigurationError):
    """A mapping uses duplicate or non-string keys."""


def parse_config(content: bytes, path: Path) -> dict[str, object]:
    """Decode the exact bytes supplied by the caller, keeping diagnostics redacted."""
    try:
        node = yaml.compose(content, Loader=yaml.SafeLoader)
        if node is not None:
            _check_nodes(node, set(), path)
        raw: object = yaml.safe_load(content)
    except (ValueError, RecursionError) as error:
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


def parse_personal(content: bytes, path: Path) -> dict[str, object]:
    """Read a personal snapshot, including the pre-versioned mixed layout.

    Old mixed files can contain numeric project keys and repeated CVAT sections.
    On that path only section names are needed for the review. Discard all
    ambiguous values and ask for fresh credentials instead of trusting a YAML
    parser's choice between duplicate logins or hosts.
    """
    try:
        return parse_config(content, path)
    except _AmbiguousYamlKeysError:
        try:
            raw = yaml.safe_load(content)
        except (yaml.YAMLError, ValueError, RecursionError) as error:
            raise ConfigurationError(f"Cannot read personal configuration {path}: {type(error).__name__}") from error
        if (
            not isinstance(raw, dict)
            or not all(isinstance(key, str) for key in raw)
            or not {"sync_roots", "ignore", "clearml"}.intersection(raw)
            or {"schema_version", "project_config", "global_config"}.intersection(raw)
            or not isinstance(raw.get("cvat"), dict)
        ):
            raise
        return dict.fromkeys(raw)


def global_shaped(raw: dict[str, object]) -> bool:
    """Protect team documents, including a team with no existing project definitions."""
    if set(raw) & _PERSONAL_ONLY_KEYS or set(_dict(raw.get("cvat"))) & _PERSONAL_ONLY_CVAT_KEYS:
        return False
    return bool(
        {"projects", "datasets", "cache_folders", "local_overrides"} & raw.keys() or _dict(raw.get("cvat")).get("host")
    )


def validate_personal(raw: dict[str, object]) -> None:
    """Only the verified attachment format is usable by ordinary commands."""
    if global_shaped(raw):
        raise GlobalConfigAsPersonalError(
            "A global configuration was supplied as the personal file. Check CVETA2_CONFIG."
        )
    version = raw.get("schema_version")
    if "schema_version" not in raw or (type(version) is int and version == 1):
        raise MigrationRequired(LEGACY_LAYOUT_MESSAGE)
    if type(version) is not int or version != PERSONAL_SCHEMA_VERSION:
        raise ConfigurationError("Unsupported personal configuration schema_version")
    if set(raw) != {"schema_version", "global_config", "cvat"}:
        raise ConfigurationError("Invalid personal configuration sections. Run cveta2 setup.")
    if not isinstance(raw["cvat"], dict):
        raise ConfigurationError("Invalid personal CVAT settings. Run cveta2 setup.")
    credentials = raw["cvat"]
    if set(credentials) - {"username", "password"} or not all(isinstance(value, str) for value in credentials.values()):
        raise ConfigurationError("Invalid personal CVAT settings. Run cveta2 setup.")
    if not isinstance(raw["global_config"], str) or not raw["global_config"].strip():
        raise ConfigurationError("Invalid personal global_config. Run cveta2 setup.")


GLOBAL_CONFIG_ENV = "CVETA2_GLOBAL_CONFIG"


def global_config_from_env() -> Path | None:
    """Select the global file from ``CVETA2_GLOBAL_CONFIG``."""
    value = os.environ.get(GLOBAL_CONFIG_ENV)
    return Path(value) if value else None


def saved_reference(raw: dict[str, object], personal: Path) -> Path | None:
    """Resolve the saved reference relative to its personal file."""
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
    raw = read_personal(personal)
    return selected_project_path(project_path, saved_reference(raw, personal))


def read_personal(path: Path) -> dict[str, object]:
    """Read and validate one personal snapshot before extracting its reference or credentials."""
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ConfigurationError(f"Cannot read personal configuration {path}: {type(error).__name__}") from error
    raw = parse_personal(content, path)
    validate_personal(raw)
    return raw


def selected_project_path(explicit: Path | None, saved: Path | None) -> Path | None:
    """Select the explicit path, environment selector or saved reference in precedence order."""
    selected = explicit or global_config_from_env() or saved
    return selected.expanduser().resolve() if selected is not None else None


def load_global_config(personal_path: Path | None = None, project_path: Path | None = None) -> ProjectConfig:
    """Load project policy from the selected global file."""
    path = project_config_path(personal_path, project_path)
    if path is None:
        raise ConfigurationError("No global configuration is selected. Run cveta2 setup.")
    return read_global_file(path)


def optional_global_config(personal_path: Path | None = None, project_path: Path | None = None) -> ProjectConfig | None:
    """Load project policy when a global file is selected."""
    path = project_config_path(personal_path, project_path)
    return read_global_file(path) if path is not None else None


def config_yaml_bytes(data: dict[str, object]) -> bytes:
    """Encode hand-editable YAML in insertion order with literal Unicode."""
    return yaml.safe_dump(data, encoding="utf-8", allow_unicode=True, sort_keys=False)


def _stage_bytes(path: Path, content: bytes, purpose: str) -> Path:
    """Create an owner-only stage beside its destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        temporary = path.with_name(f".{path.name}.{purpose}-{secrets.token_hex(8)}")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        break
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        # A failed or interrupted save must remove even a partially written credential file.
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


def personal_document(global_path: Path, candidate: "CvatConnectionSettings") -> dict[str, object]:
    """Keep just the attached global file and the credentials verified for it."""
    return {
        "schema_version": PERSONAL_SCHEMA_VERSION,
        "global_config": str(global_path),
        "cvat": {"username": candidate.username, "password": candidate.password},
    }


def create_personal_file(path: Path, document: dict[str, object]) -> None:
    """Publish a complete private configuration only if the destination is still free."""
    validate_personal(document)
    stage = _stage_bytes(path, config_yaml_bytes(document), "create")
    try:
        os.link(stage, path)
    except FileExistsError as error:
        raise ConfigurationError(f"Личная конфигурация {path} уже существует. Повторите cveta2 setup.") from error
    finally:
        stage.unlink(missing_ok=True)


def read_global_file(path: Path) -> ProjectConfig:
    """Read and validate one global file as written; a personal file is never read."""
    return _validate_global_document(path, read_config(path))


def _validate_global_document(path: Path, document: dict[str, object]) -> ProjectConfig:
    try:
        return ProjectConfig.model_validate(document)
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


_GLOBAL_SETTINGS = frozenset({"cvat.host", "cvat.organization", "cache_folders"})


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
    (``cvat.host``, ``cvat.organization``, ``cache_folders``) and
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
    project_config_path(personal_path, path)
    raw = parse_config(original, path)
    config = _validate_global_document(path, raw)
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
    output = updated.model_dump()
    changed = set(keys.values()) | new_projects.keys()
    # Preserve the source representation of definitions this write did not edit.
    output["projects"].update({key: value for key, value in _dict(raw.get("projects")).items() if key not in changed})
    output.update({key: raw[key] for key in ("datasets", "local_overrides") if key in raw})
    _private_write(path, config_yaml_bytes(output), preserve_permissions=True)
    return path
