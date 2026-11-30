"""Configuration loading with priority: env > config file > preset > defaults."""

import os
import stat
import sys
from pathlib import Path
from typing import ClassVar, NamedTuple, Self, override

from loguru import logger
from pydantic import BaseModel, Field, PrivateAttr, field_validator

from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.config.project import (
    optional_global_config,
    read_global_file,
    read_personal,
    saved_reference,
    selected_project_path,
    write_shared_project_fields,
)
from cveta2.adapters.files.cache_folders import folder_state
from cveta2.application.settings import (
    CacheProjectSettings,
    IgnoredTask,
    _none_if_falsy,
)
from cveta2.domain.cache_folders import encode_cache_component
from cveta2.domain.configuration.models import (
    ConfigurationError,
    ProjectConfig,
    ProjectDefinition,
)
from cveta2.domain.errors import (
    Cveta2Error,
    InteractiveModeRequiredError,
    MissingCredentialsError,
)

CONFIG_DIR = Path.home() / ".config" / "cveta2"
CONFIG_PATH = CONFIG_DIR / "config.yaml"


def _env_flag(name: str, expected: str) -> bool:
    """Return True when environment variable *name* equals *expected*.

    Comparison is case-insensitive; an unset variable never matches.
    """
    return os.environ.get(name, "").lower() == expected


def is_interactive_disabled() -> bool:
    """Return True when CVETA2_NO_INTERACTIVE is set to 'true' (case-insensitive)."""
    return _env_flag("CVETA2_NO_INTERACTIVE", "true")


def stdin_is_terminal() -> bool:
    """Return True when standard input is an open terminal.

    A pipe that never delivers a byte would leave a prompt waiting. Python sets
    ``sys.stdin`` to ``None`` when the descriptor is closed, and a stream the
    host closed raises instead of answering.
    """
    stream = sys.stdin
    if stream is None:
        return False
    try:
        return stream.isatty()
    except ValueError:
        return False


def prompts_available() -> bool:
    """Return True when a prompt may be shown: not switched off, and a terminal to ask at."""
    return not is_interactive_disabled() and stdin_is_terminal()


def is_cache_disabled() -> bool:
    """Return True when CVETA2_DISABLE_CACHE is set to 'true' (case-insensitive)."""
    return _env_flag("CVETA2_DISABLE_CACHE", "true")


def should_raise_on_fetch_failure() -> bool:
    """Return True when CVETA2_RAISE_ON_FAILURE requests aborting on first error."""
    return _env_flag("CVETA2_RAISE_ON_FAILURE", "true")


def require_interactive(hint: str) -> None:
    """Raise if interactive prompts are disabled.

    Parameters
    ----------
    hint:
        Human-readable explanation of which CLI flag / env var the caller
        should use instead of an interactive prompt.

    """
    if is_interactive_disabled():
        raise InteractiveModeRequiredError(f"Interactive prompt required but CVETA2_NO_INTERACTIVE=true. {hint}")
    if not stdin_is_terminal():
        raise InteractiveModeRequiredError(f"Interactive prompt required but standard input is not a terminal. {hint}")


def get_config_path(config_path: Path | None = None) -> Path:
    """Return path to config file.

    Uses *config_path* if provided, otherwise CVETA2_CONFIG env var,
    otherwise default CONFIG_PATH.
    """
    if config_path is not None:
        return config_path
    path = os.environ.get("CVETA2_CONFIG")
    return Path(path) if path else CONFIG_PATH


def get_projects_cache_path(config_path: Path | None = None) -> Path:
    """Path to projects cache YAML (same directory as config file)."""
    return get_config_path(config_path).parent / "projects.yaml"


def _attached_to_host(reference: Path, host: str) -> bool:
    try:
        return read_global_file(reference).cvat.host == host
    except (ConfigurationError, OSError):
        return False


def _restrict_to_owner(path: Path) -> None:
    """Remove group/other access from a password-bearing file the user owns.

    Files written by older versions followed the umask (often ``0644``).  A
    file owned by someone else, or a refused ``chmod``, is reported, not fatal.
    """
    if os.name != "posix":
        return
    try:
        status = path.stat()
        if not stat.S_IMODE(status.st_mode) & 0o077:
            return
        if status.st_uid != os.getuid():
            logger.warning(f"Файл с паролем {path} доступен другим пользователям; ограничьте права до 0600.")
            return
        path.chmod(0o600)
    except OSError as error:
        logger.warning(f"Не удалось ограничить права файла с паролем {path}: {type(error).__name__}.")
        return
    logger.warning(f"Права файла с паролем {path} ограничены до 0600.")


def _shared_section(section: str, personal: object, shared: ProjectConfig) -> object:
    """Supply policy exclusively from shared data while keeping local paths."""
    if section == "sync_roots":
        return {key: value.sync_root for key, value in shared.projects.items() if value.sync_root is not None}
    if section == "ignore":
        return {key: value.ignore for key, value in shared.projects.items() if value.ignore}
    if section == "cache":
        result = dict(personal) if isinstance(personal, dict) else {}
        projects = dict(result.get("projects", {}))
        for key, value in shared.projects.items():
            local_value = projects.get(key, {})
            local = dict(local_value) if isinstance(local_value, dict) else {}
            if value.ignored_prefix is not None:
                local["ignored_prefix"] = value.ignored_prefix
            if value.task_cache_s3 is not None:
                local["task_cache_s3"] = value.task_cache_s3
            if local:
                projects[key] = local
        result["projects"] = projects
        return result
    return personal


def _split_cache_policy(
    values: dict[str, object], shared: ProjectConfig, loaded: object = None
) -> dict[str, dict[str, object]]:
    """Remove shared fields from serialized local cache values.

    With *loaded* (the section as serialized when it was loaded), only policy
    the caller edited since then counts as a change; otherwise every value
    that differs from *shared* does.
    """
    changes: dict[str, dict[str, object]] = {}
    projects = values.get("projects", {})
    loaded_projects = _dict_value(_dict_value(loaded).get("projects"))
    if isinstance(projects, dict):
        for name, fields in projects.items():
            if not isinstance(fields, dict):
                continue
            policy = {key: fields.pop(key) for key in ("ignored_prefix", "task_cache_s3") if key in fields}
            if policy:
                selected_project = shared.projects.get(name)
                if selected_project is None:
                    raise ConfigurationError(f"Unknown shared project: {name}")
                if loaded is None:
                    changed = {key: value for key, value in policy.items() if value != getattr(selected_project, key)}
                else:
                    before = _dict_value(loaded_projects.get(name))
                    changed = {key: value for key, value in policy.items() if value != before.get(key)}
                if changed:
                    changes[name] = changed
    values["projects"] = (
        {name: fields for name, fields in projects.items() if fields} if isinstance(projects, dict) else {}
    )
    if any(values.values()):
        raise ConfigurationError("Cache directories belong in the global cache_folders list.")
    return changes


def _dict_value(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _snapshot_values(changes: dict[str, dict[str, object]], snapshot: ProjectConfig) -> dict[str, dict[str, object]]:
    """Shared values of the changed fields as they were when the section loaded."""
    expected: dict[str, dict[str, object]] = {}
    for name, fields in changes.items():
        project = snapshot.projects.get(name)
        expected[name] = {
            field: getattr(project, field)
            if project is not None
            else ProjectDefinition.model_fields[field].get_default(call_default_factory=True)
            for field in fields
        }
    return expected


class _SharedBaseline(NamedTuple):
    """What a section saw when it last loaded or saved shared policy."""

    snapshot: ProjectConfig
    section: object  # the section's own serialized form


def _save_shared_section(
    path: Path,
    section: str,
    serialized: object,
    shared: ProjectConfig,
    baseline: _SharedBaseline | None = None,
) -> object:
    """Route explicit policy edits to shared storage; local saves do not shadow it.

    With a *baseline*, only projects the caller edited since it was taken are
    written, so another writer's later change to a different project survives;
    a concurrent change to the same field is refused instead of overwritten.
    Without one (a section built in memory) every value that differs from the
    current shared file is written.
    """
    snapshot, loaded = baseline if baseline is not None else (None, None)
    changes: dict[str, dict[str, object]] = {}
    values = dict(serialized) if isinstance(serialized, dict) else {}
    if section in {"sync_roots", "ignore"}:
        field = "sync_root" if section == "sync_roots" else "ignore"
        default: object = None if field == "sync_root" else []
        unknown = set(values) - set(shared.projects)
        if unknown:
            raise ConfigurationError(f"Unknown shared projects: {sorted(unknown)}")
        if snapshot is None:
            for key, project in shared.projects.items():
                value = values.get(key, default)
                if value != getattr(project, field):
                    changes[key] = {field: value}
        else:
            before = _dict_value(loaded)
            for name in sorted(set(values) | set(before)):
                value = values.get(name, default)
                if value != before.get(name, default):
                    changes[name] = {field: value}
    elif section == "cache":
        changes = _split_cache_policy(values, shared, loaded if snapshot is not None else None)
    if changes:
        expected = _snapshot_values(changes, snapshot) if snapshot is not None else None
        write_shared_project_fields(path, changes, expected=expected)
    return values or None


class SectionConfig(BaseModel):
    """Base for config-YAML sections: generic ``load``/``save`` via pydantic.

    Subclasses set ``section_key`` (their top-level YAML key) and may
    override ``_wrap_raw`` (map the raw section value onto model fields)
    and ``_to_raw`` (model → YAML value; ``None`` removes the section).
    """

    section_key: ClassVar[str]
    # Shared policy as of the last load/save, so a save writes only this
    # instance's edits (see ``_save_shared_section``).
    _shared_baseline: _SharedBaseline | None = PrivateAttr(default=None)

    @classmethod
    def _wrap_raw(cls, raw: dict[str, object]) -> dict[str, object]:
        """Map the raw YAML section mapping onto model fields."""
        return raw

    def _dump(self) -> dict[str, object]:
        """Model → YAML-safe mapping with defaulted fields dropped.

        ``mode="json"`` is load-bearing: ``Path`` values (``image_cache``,
        ``cache.images_root``) have no ``yaml.safe_dump`` representer, so the
        python-mode dump cannot be written at all.  Every optional field in
        this hierarchy defaults to ``None``, so ``exclude_defaults`` already
        subsumes ``exclude_none``.
        """
        return self.model_dump(mode="json", exclude_defaults=True)

    def _to_raw(self) -> object | None:
        """Serialize to the YAML section value; ``None`` removes the section."""
        return self._dump() or None

    @classmethod
    def load(cls, config_path: Path | None = None, *, project_path: Path | None = None) -> Self:
        """Load this section from the config YAML (defaults when absent)."""
        path = get_config_path(config_path)
        shared = optional_global_config(path, project_path)
        raw = _shared_section(cls.section_key, None, shared) if shared is not None else None
        section = cls.model_validate(cls._wrap_raw(raw)) if isinstance(raw, dict) else cls()
        if shared is not None:
            section._remember_shared(shared)  # noqa: SLF001 - this factory owns the snapshot
        return section

    def project_keys(self, name: str, project_id: int | None) -> tuple[str, ...]:
        """Prefer the stable configuration key. A legacy personal name must not belong to another ID."""
        if self._shared_baseline is None or project_id is None:
            return (name,)
        shared = self._shared_baseline.snapshot
        key = shared.key_for_id(project_id)
        keys = (key,) if key is not None else ()
        return keys if name in shared.projects else (*keys, name)

    def project_key(self, name: str, project_id: int | None) -> str:
        """Return the key for an explicit write, refusing another project's binding."""
        keys = self.project_keys(name, project_id)
        if not keys:
            raise ConfigurationError(
                f"Configure a separate project key for CVAT ID {project_id} before saving its settings."
            )
        return keys[0]

    def _remember_shared(self, shared: ProjectConfig) -> None:
        """Keep the loaded project policy as the baseline of later team writes."""
        self._shared_baseline = _SharedBaseline(shared, self._to_raw())

    def save(self, config_path: Path | None = None) -> Path:
        """Save explicit team-owned policy edits without writing a personal setting."""
        path = get_config_path(config_path)
        if self.section_key not in {"ignore", "sync_roots", "cache"}:
            raise ConfigurationError("Personal settings cannot be saved. Run cveta2 setup.")
        shared = optional_global_config(path)
        if shared is None:
            raise ConfigurationError("Team project settings require a global file. Run cveta2 setup.")
        _save_shared_section(path, self.section_key, self._to_raw(), shared, self._shared_baseline)
        refreshed = optional_global_config(path)
        if refreshed is not None:
            self._remember_shared(refreshed)
        return path


class _ProjectsSection(SectionConfig):
    """Section whose YAML value is directly the ``projects`` mapping."""

    @classmethod
    @override
    def _wrap_raw(cls, raw: dict[str, object]) -> dict[str, object]:
        return {"projects": raw}

    @override
    def _to_raw(self) -> object | None:
        return self._dump().get("projects") or None


def _parse_timeout_env(raw: str | None) -> float | None:
    """Parse CVETA2_DATA_TIMEOUT env value; warn and return None on garbage."""
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        logger.warning("Некорректное значение CVETA2_DATA_TIMEOUT — ожидается число секунд; таймаут не применяется.")
        return None


class CvatConfig(BaseModel):
    """CVAT connection settings."""

    host: str = ""
    organization: str | None = None
    username: str | None = None
    password: str | None = None
    request_timeout: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    _source_path: Path | None = PrivateAttr(default=None)

    @field_validator("organization")
    @classmethod
    def personal_workspace(cls, value: str | None) -> str | None:
        """Normalize the existing empty-organization personal-workspace alias."""
        return value or None

    @field_validator("host")
    @classmethod
    def _strip_host_trailing_slash(cls, value: str) -> str:
        """Normalize host URL by stripping trailing slashes."""
        return value.rstrip("/")

    @classmethod
    def _from_cvat_section(cls, data: dict[str, object]) -> Self:
        """Build from a raw YAML top-level dict (reads the ``cvat`` key)."""
        cvat_section = data.get("cvat")
        if not isinstance(cvat_section, dict):
            return cls()
        return cls(**{k: v for k, v in cvat_section.items() if k in cls.model_fields})

    @classmethod
    def from_file(cls, path: Path = CONFIG_PATH) -> Self:
        """Load config from a YAML file.  Returns empty config if file is missing.

        An older personal layout raises :class:`MigrationRequired`; the file is not changed.
        """
        return cls._from_personal(read_personal(path), path)

    @classmethod
    def _from_personal(cls, raw: dict[str, object], path: Path) -> Self:
        cfg = cls._from_cvat_section(raw)
        cfg._source_path = path  # noqa: SLF001 - this factory owns the model source
        if cfg.password:
            _restrict_to_owner(path)
        return cfg

    @property
    def source_path(self) -> Path | None:
        """Personal file this configuration was loaded from, if any."""
        return self._source_path

    @classmethod
    def from_env(cls) -> Self:
        """Build config from environment variables."""
        return cls(
            username=os.environ.get("CVAT_USERNAME"),
            password=os.environ.get("CVAT_PASSWORD"),
            request_timeout=_parse_timeout_env(os.environ.get("CVETA2_DATA_TIMEOUT")),
        )

    def merge(self, override: "CvatConfig") -> "CvatConfig":
        """Return a new config where *override* values take priority over self.

        Only non-empty / non-None values from *override* win.
        """
        merged = CvatConfig(
            host=override.host or self.host,
            organization=override.organization or self.organization,
            username=override.username or self.username,
            password=override.password or self.password,
            request_timeout=(
                override.request_timeout if override.request_timeout is not None else self.request_timeout
            ),
        )
        # This model method owns source provenance for both model instances.
        merged._source_path = override._source_path or self._source_path  # noqa: SLF001
        return merged

    @classmethod
    def load(cls, config_path: Path | None = None, *, project_path: Path | None = None) -> "CvatConfig":
        """Load the selected identity and use saved credentials only for their attached server."""
        path = get_config_path(config_path)
        raw = read_personal(path)
        saved = saved_reference(raw, path)
        selected = selected_project_path(project_path, saved)
        cfg = cls._from_personal(raw, path)
        if selected is not None:
            identity = read_global_file(selected).cvat
            if saved is not None and saved.resolve() != selected and not _attached_to_host(saved, identity.host):
                cfg = cfg.model_copy(update={"username": None, "password": None})
            cfg = cfg.model_copy(update={"host": identity.host, "organization": identity.organization})
        return cfg.merge(cls.from_env())

    def save_to_file(self, path: Path = CONFIG_PATH) -> Path:
        """Direct callers to the verified credential writer."""
        raise ConfigurationError(f"To update credentials in {path}, run cveta2 setup.")

    def require_credentials(self) -> Self:
        """Return self when credentials are present; raise otherwise.

        Never prompts.  The CLI layer prompts for missing credentials
        before opening a client (``cveta2.interfaces.commands._bootstrap``).

        Both halves of the message carry an ``f`` prefix on purpose, matching
        every other raise in the mutation-gated modules: mutmut's string
        operator fires on plain literals only, and prose is not behaviour
        (see the ``do_not_mutate_patterns`` note in pyproject.toml).
        """
        if self.username and self.password:
            return self
        raise MissingCredentialsError(
            "Учётные данные CVAT не настроены. Задайте CVAT_USERNAME и CVAT_PASSWORD или запустите cveta2 setup."
        )


def _coerce_mapping_scalars(value: object) -> object:
    """Coerce a raw YAML mapping's keys and values to str (pre-validation).

    A ``null`` or empty value means "not configured", as in
    :class:`CacheConfig`; ``str(None)`` would otherwise become a real path.
    """
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items() if v is not None and v != ""}
    return value


class ImageCacheConfig(_ProjectsSection):
    """Per-project mapping: project_name -> local directory for images.

    The explicit entry here wins; projects without one fall back to the
    ``cache.images_root`` setting (see :class:`CacheConfig` and
    :func:`resolve_images_cache_dir`).
    """

    section_key: ClassVar[str] = "image_cache"

    projects: dict[str, Path] = Field(default_factory=dict)

    coerce_scalars = field_validator("projects", mode="before")(_coerce_mapping_scalars)

    def get_cache_dir(self, project_name: str, project_id: int | None = None) -> Path | None:
        """Return the cache directory for *project_name*, or None if not configured."""
        return next(
            (self.projects[key] for key in self.project_keys(project_name, project_id) if key in self.projects), None
        )

    def set_cache_dir(self, project_name: str, path: Path) -> None:
        """Add or update the cache directory for *project_name*."""
        self.projects[project_name] = path


class CacheConfig(SectionConfig):
    """Global cache settings plus per-project overrides.

    ``images_root`` is only the fallback image-cache root: an explicit
    per-project path in the ``image_cache`` section
    (:class:`ImageCacheConfig`) always wins.
    """

    section_key: ClassVar[str] = "cache"

    images_root: Path | None = None
    tasks_root: Path | None = None
    projects: dict[str, CacheProjectSettings] = Field(default_factory=dict)

    none_if_falsy = field_validator("images_root", "tasks_root", mode="before")(_none_if_falsy)

    @field_validator("projects", mode="before")
    @classmethod
    def _drop_non_mapping_projects(cls, value: object) -> object:
        if not isinstance(value, dict):
            return {}
        return {str(k): v if isinstance(v, (dict, CacheProjectSettings)) else {} for k, v in value.items()}

    @override
    def _to_raw(self) -> object | None:
        data = self._dump()
        projects = data.get("projects")
        if isinstance(projects, dict):
            pruned = {name: entry for name, entry in projects.items() if entry}
            if pruned:
                data["projects"] = pruned
            else:
                data.pop("projects")
        return data or None

    def for_project(self, project_name: str, project_id: int | None = None) -> CacheProjectSettings:
        """Resolve effective settings for *project_name* (overrides win)."""
        entries = [self.projects[key] for key in self.project_keys(project_name, project_id) if key in self.projects]
        project = entries[0] if entries else CacheProjectSettings()
        return CacheProjectSettings(
            images_root=next((entry.images_root for entry in entries if entry.images_root), self.images_root),
            tasks_root=next((entry.tasks_root for entry in entries if entry.tasks_root), self.tasks_root),
            ignored_prefix=project.ignored_prefix,
            task_cache_s3=project.task_cache_s3,
        )


def cache_dir_for_project(root: Path, project_name: str) -> Path:
    """Return a contained cache component, percent-encoding unsafe characters."""
    destination = root / encode_cache_component(project_name)
    if not destination.resolve().is_relative_to(root.resolve()):
        raise Cveta2Error(f"Путь кэша проекта {project_name!r} выходит за корень {root}")
    return destination


def images_cache_dir_from(
    image_cache: "ImageCacheConfig",
    project_settings: CacheProjectSettings,
    project_name: str,
    project_id: int | None = None,
) -> Path | None:
    """Return the image-cache dir for a project from already-loaded config.

    The explicit ``image_cache`` entry wins; otherwise the project's
    effective ``images_root`` yields ``images_root/<sanitized_name>``;
    with neither configured the result is None.
    """
    cached_dir = image_cache.get_cache_dir(project_name, project_id)
    if cached_dir is not None:
        return cached_dir
    if project_settings.images_root is not None:
        return cache_dir_for_project(project_settings.images_root, project_name)
    return None


def _personal_images_cache_dir(project_name: str, config_path: Path | None, project_id: int | None) -> Path | None:
    """Load the ``image_cache`` and ``cache`` sections and resolve the dir."""
    return images_cache_dir_from(
        ImageCacheConfig.load(config_path),
        CacheConfig.load(config_path).for_project(project_name, project_id),
        project_name,
        project_id,
    )


def resolve_images_cache_dir(
    project_name: str,
    config_path: Path | None = None,
    project_id: int | None = None,
    *,
    organization: str | None = None,
) -> Path | None:
    """Return the directory that holds the images of a project.

    When the global file lists shared cache folders, this is the project's
    directory in the first folder, whether or not it exists; its name
    contains the CVAT project ID, so *project_id* is required
    (``Cveta2Error`` without it). *organization* ``None`` means the global
    file's organization and ``""`` the personal workspace.

    Without shared cache folders the ``image_cache`` and ``cache`` sections
    of the personal file decide, *organization* is not used, and the result
    is ``None`` when neither names a directory.
    """
    locations = resolve_cache_locations(get_config_path(config_path))
    if not locations.configured:
        return _personal_images_cache_dir(project_name, config_path, project_id)
    if project_id is None:
        raise Cveta2Error(
            "resolve_images_cache_dir: with cache_folders configured, pass project_id: "
            "the image directory name contains the CVAT project ID"
        )
    return locations.project_image_dirs(project_name, project_id, organization)[0]


def resolve_images_cache_dirs(
    project_name: str,
    config_path: Path | None = None,
    project_id: int | None = None,
    *,
    organization: str | None = None,
) -> list[Path]:
    """Return every directory that may hold the images of a project, in the order they are searched.

    When the global file lists shared cache folders, this is the project's
    directory in each folder that can be read right now, in list order; a
    folder that is missing or unreadable is left out. *project_id* and
    *organization* are as in :func:`resolve_images_cache_dir`.

    Without shared cache folders the result is the single directory of
    :func:`resolve_images_cache_dir`, or an empty list when none is configured.
    """
    locations = resolve_cache_locations(get_config_path(config_path))
    if not locations.configured:
        single = _personal_images_cache_dir(project_name, config_path, project_id)
        return [] if single is None else [single]
    if project_id is None:
        raise Cveta2Error(
            "resolve_images_cache_dirs: with cache_folders configured, pass project_id: "
            "the image directory name contains the CVAT project ID"
        )
    directories = locations.project_image_dirs(project_name, project_id, organization)
    return [
        directory
        for folder, directory in zip(locations.folders, directories, strict=True)
        if folder_state(folder) in {"ok", "read_only"}
    ]


class SyncRootsConfig(_ProjectsSection):
    """Per-project mapping: project_name -> S3 root for image downloads.

    A root is either a full ``s3://bucket/prefix`` URL or a bare prefix
    string applied to the project's own CVAT bucket.
    """

    section_key: ClassVar[str] = "sync_roots"

    projects: dict[str, str] = Field(default_factory=dict)

    coerce_scalars = field_validator("projects", mode="before")(_coerce_mapping_scalars)

    def get_root(self, project_name: str, project_id: int | None = None) -> str | None:
        """Return the sync root for *project_name*, or None if not configured."""
        return next(
            (self.projects[key] for key in self.project_keys(project_name, project_id) if key in self.projects), None
        )


class IgnoreConfig(_ProjectsSection):
    """Per-project mapping of ignored tasks.

    Ignored tasks are treated as permanently in-progress and skipped entirely.
    Each entry stores both the task ID and its human-readable name.
    Loading supports both the new format (list of ``{id, name}`` dicts)
    and the legacy format (list of bare ints); saving always writes the
    new format.
    """

    section_key: ClassVar[str] = "ignore"

    projects: dict[str, list[IgnoredTask]] = Field(default_factory=dict)

    @field_validator("projects", mode="before")
    @classmethod
    def _parse_entries(cls, value: object) -> object:
        if not isinstance(value, dict):
            return {}
        projects: dict[str, list[IgnoredTask]] = {}
        for project_name, entries in value.items():
            if not isinstance(entries, list):
                continue
            parsed = [item if isinstance(item, IgnoredTask) else _parse_ignore_entry(item) for item in entries]
            cleaned = [entry for entry in parsed if entry is not None]
            if cleaned:
                projects[str(project_name)] = cleaned
        return projects

    def get_ignored_tasks(self, project_name: str) -> list[int]:
        """Return the list of ignored task IDs for *project_name*."""
        return [t.id for t in self.projects.get(project_name, [])]

    def get_ignored_entries(self, project_name: str) -> list[IgnoredTask]:
        """Return the full ignored-task entries for *project_name*."""
        return list(self.projects.get(project_name, []))

    def get_silent_task_ids(self, project_name: str) -> set[int]:
        """Return task IDs where ``silent=True`` for *project_name*."""
        return {t.id for t in self.projects.get(project_name, []) if t.silent}

    def add_task(
        self,
        project_name: str,
        task_id: int,
        task_name: str,
        description: str = "",
        *,
        silent: bool = False,
    ) -> bool:
        """Add a task to the ignore list for *project_name*.

        Returns True if the task was newly added; an existing id is left
        untouched.
        """
        entries = self.projects.setdefault(project_name, [])
        if any(e.id == task_id for e in entries):
            return False
        entries.append(IgnoredTask(id=task_id, name=task_name, description=description, silent=silent))
        return True

    def remove_task(self, project_name: str, task_id: int) -> bool:
        """Remove a task from the ignore list for *project_name*.

        Returns True if the task was found and removed.
        """
        entries = self.projects.get(project_name, [])
        for i, e in enumerate(entries):
            if e.id == task_id:
                entries.pop(i)
                if not entries:
                    del self.projects[project_name]
                return True
        return False


def _parse_ignore_entry(raw: object) -> IgnoredTask | None:
    """Parse a single ignore entry (new dict format or legacy bare int)."""
    if isinstance(raw, dict) and "id" in raw:
        try:
            return IgnoredTask(
                id=int(raw["id"]),
                name=str(raw.get("name", "")),
                description=str(raw.get("description", "")),
                silent=bool(raw.get("silent")),
            )
        except (TypeError, ValueError) as e:
            logger.warning(f"Пропущена некорректная запись ignore (id={raw.get('id')!r}): {e}")
            return None
    if isinstance(raw, int):
        return IgnoredTask(id=raw, name="")
    if isinstance(raw, str) and raw.strip().isdigit():
        return IgnoredTask(id=int(raw), name="")
    return None


class UploadConfig(SectionConfig):
    """Settings for the ``upload`` command."""

    section_key: ClassVar[str] = "upload"

    # images_per_job reaches CVAT as segment_size and divides the job-count
    # estimate, so a hand-written 0 either fails inside CVAT or raises
    # ZeroDivisionError after the task was already created. Rejecting it at
    # load time names the setting instead.
    images_per_job: int = Field(default=100, gt=0)
    # CVAT rejects a chunk quality of 0 since 2.65, so the range is 1-100.
    image_quality: int = Field(default=100, ge=1, le=100)


class NetworkConfig(SectionConfig):
    """Transfer concurrency and retry budget.

    ``cvat_workers`` stays deliberately smaller than ``s3_workers``: CVAT
    rate-limits well before object storage does, and every 429 it returns
    costs a backoff sleep that eats the parallelism it was meant to buy.
    """

    section_key: ClassVar[str] = "network"

    s3_workers: int = Field(default=16, gt=0)
    cvat_workers: int = Field(default=4, gt=0)
    # Below 2 there is no retry at all, which is the behaviour this setting
    # exists to replace.
    retry_attempts: int = Field(default=5, ge=2)
    retry_max_wait: float = Field(default=30.0, gt=0)

    @classmethod
    def resolve(cls, config_path: Path | None = None, *, project_path: Path | None = None) -> Self:
        """Resolve per-run network controls over the validated defaults."""
        return cls.load(config_path, project_path=project_path).with_environment()

    def with_environment(self) -> Self:
        """Apply the supported worker and retry controls to this baseline."""
        return self.model_copy(
            update={
                "s3_workers": _parse_int_env("CVETA2_S3_WORKERS") or self.s3_workers,
                "cvat_workers": _parse_int_env("CVETA2_CVAT_WORKERS") or self.cvat_workers,
                "retry_attempts": _parse_int_env("CVETA2_RETRY_ATTEMPTS", minimum=2) or self.retry_attempts,
            }
        )


def _parse_int_env(name: str, minimum: int = 1) -> int | None:
    """Read an int of at least *minimum* from the environment.

    Garbage and out-of-range values are warned about and ignored, never
    raised: the file or default value must survive a typo in the shell.
    """
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        logger.warning(f"Некорректное значение {name} — ожидается целое число; значение игнорируется.")
        return None
    if value < minimum:
        logger.warning(f"Значение {name} должно быть не меньше {minimum}; игнорируется.")
        return None
    return value


__all__ = ["CacheProjectSettings", "IgnoredTask"]
