"""Versioned neutral contracts for shared configuration."""

import re
import warnings
from pathlib import PurePath
from typing import Literal, Self
from urllib.parse import SplitResult, urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from cveta2.domain.cache_folders import validate_cache_folders
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.paths import validate_sync_root


class ConfigurationError(Cveta2Error):
    """The selected configuration could not be read, validated or updated."""


class MigrationRequired(ConfigurationError):  # noqa: N818 - actionable migration contract.
    """The personal configuration has an older layout; ``cveta2 setup`` migrates it."""


class StrictModel(BaseModel):
    """Reject misspelled contract fields instead of silently losing policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)


_URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_HIDDEN_USERINFO = "***"


def _url_parts(value: str) -> SplitResult | None:
    """Split *value* as a URL, or return ``None`` when it cannot be parsed; the validators refuse it then."""
    try:
        return urlsplit(value)
    except ValueError:
        return None


def has_url_userinfo(value: str) -> bool:
    """Say whether a URL-typed value may carry a login or password before its host.

    ``urlsplit`` ends the authority at the first ``/``, ``?`` or ``#``, so it
    misses a secret that holds one of them unencoded (AWS secret keys often
    hold ``/``). The rule here looks at the text after ``scheme://``, or at the
    whole value when it has no scheme, and says yes when it has an ``@`` and:

    - the ``@`` comes before the first ``/``, ``?`` or ``#`` (ordinary userinfo,
      also before a malformed host such as ``[::1``); or
    - the text before the last ``@`` contains ``:`` (a password that holds
      ``/``, ``?`` or ``#``); or
    - ``urlsplit`` finds a username or password, or cannot parse the value.

    A value without ``@`` never has userinfo. An ``@`` only in the path or
    query (``https://host/a@b``, ``?x=a@b``) is not userinfo. The rule
    over-detects on purpose: ``https://host:8080/a@b`` is flagged, since a
    secret that starts with digits looks like a port.
    """
    if "@" not in value:
        return False
    scheme = _URL_SCHEME.match(value)
    rest = value[scheme.end() :] if scheme else value
    authority_end = min((i for i in map(rest.find, "/?#") if i >= 0), default=len(rest))
    if "@" in rest[:authority_end] or ":" in rest.rpartition("@")[0]:
        return True
    parts = _url_parts(value)
    return parts is None or bool(parts.username or parts.password)


def looks_like_url(value: str) -> bool:
    """Say whether a value meant to be a local path is shaped like a URL and so may hold a secret.

    That is any ``://``, and :func:`has_url_userinfo` in a value that is not an
    absolute path or that starts like a network-path reference (two slashes or
    two backslashes): ``/data/team:a@b`` is a directory, ``user:pass@host/x``
    and ``//user:pass@host/x`` are not.
    """
    network = value.startswith(("//", "\\\\"))
    return "://" in value or ((network or not PurePath(value).is_absolute()) and has_url_userinfo(value))


def is_url_root(value: str) -> bool:
    """Say whether a local root is really a URL: any ``://``, or a network-path reference with userinfo.

    Narrower than :func:`looks_like_url`: a relative root with ``@``
    (``photos@2024``) is a directory and stays usable.
    """
    return "://" in value or (value.startswith(("//", "\\\\")) and has_url_userinfo(value))


def hide_url_userinfo(value: str) -> str:
    """Return a URL-typed value with any userinfo (see :func:`has_url_userinfo`) replaced by ``***``.

    Everything from after ``scheme://`` up to the last ``@`` is hidden; a value
    that cannot be parsed and has no ``@`` is hidden whole.
    """
    if not has_url_userinfo(value):
        return value if _url_parts(value) is not None else _HIDDEN_USERINFO
    scheme = _URL_SCHEME.match(value)
    prefix = scheme.group() if scheme else ""
    return f"{prefix}{_HIDDEN_USERINFO}@{value.rpartition('@')[2]}"


class CvatIdentity(StrictModel):
    """One shared CVAT server and optional organization."""

    host: str = Field(min_length=1)
    organization: str | None = None

    @field_validator("organization")
    @classmethod
    def personal_workspace(cls, value: str | None) -> str | None:
        """Treat empty CVAT organization slugs and null as the personal workspace."""
        return value or None

    @field_validator("host")
    @classmethod
    def public_host(cls, value: str) -> str:
        """Keep credentials out of the shared server identity."""
        parts = _url_parts(value)
        if parts is None or has_url_userinfo(value) or parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("CVAT host must be HTTP(S) without credentials")
        return value.rstrip("/")


def _public_http_url(value: str) -> str:
    """Do not permit credential-bearing endpoints in portable policy."""
    parts = _url_parts(value)
    if parts is None or has_url_userinfo(value) or parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("Class API must be HTTP(S) without embedded credentials")
    return value


class ClearMLDestination(StrictModel):
    """Exact project and dataset name; no recursive project matching."""

    project: str = Field(min_length=1)
    dataset: str = Field(min_length=1)
    output_uri: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("output_uri")
    @classmethod
    def public_output_uri(cls, value: str | None) -> str | None:
        """Accept any ClearML storage scheme, but keep credentials out of shared policy."""
        if value is None:
            return value
        if not value or _url_parts(value) is None or has_url_userinfo(value):
            raise ValueError("ClearML output URI must be nonempty and without embedded credentials")
        return value


class PublicationSettings(StrictModel):
    """Where and how one project's bundles are published; `None` roots mean the derived default."""

    clearml: ClearMLDestination
    api_url: str
    empty_classes: list[int] = Field(default_factory=list)
    s3_roots: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("api_url")
    @classmethod
    def public_class_api(cls, value: str) -> str:
        """Do not permit credential-bearing endpoints in portable policy."""
        return _public_http_url(value)


class ProjectDefinition(StrictModel):
    """Shared project identity and source interpretation, without local paths."""

    id: int = Field(ge=0)
    sync_root: str | None = None
    ignored_prefix: str | None = None
    task_cache_s3: str | None = None
    ignore: list[dict[str, JsonValue]] = Field(default_factory=list)
    publication: PublicationSettings | None = Field(default=None, exclude_if=lambda value: value is None)

    s3_root = field_validator("sync_root", "task_cache_s3")(staticmethod(validate_sync_root))

    @model_validator(mode="before")
    @classmethod
    def discard_legacy_name(cls, value: object) -> object:
        """Accept older global files and omit their cached name from future writes."""
        if isinstance(value, dict) and "name" in value:
            warnings.warn(
                "projects.<key>.name is obsolete. The CVAT project ID selects its policy.", UserWarning, stacklevel=2
            )
            return {key: item for key, item in value.items() if key != "name"}
        return value

    @field_validator("ignore")
    @classmethod
    def ignored_tasks(cls, values: list[dict[str, JsonValue]]) -> list[dict[str, JsonValue]]:
        """Validate shared exclusion records before any source is contacted."""
        for entry in values:
            task_id = entry.get("id")
            if (
                set(entry) - {"id", "name", "description", "silent"}
                or isinstance(task_id, bool)
                or not isinstance(task_id, int)
                or task_id < 0
                or any(not isinstance(entry[key], str) for key in ("name", "description") if key in entry)
                or ("silent" in entry and not isinstance(entry["silent"], bool))
            ):
                raise ValueError("Invalid shared ignored-task record")
        return values


class ProjectConfig(StrictModel):
    """The global file: authoritative team policy without credentials.

    Its only local paths are the shared cache folders (``cache_folders``).
    """

    schema_version: Literal[1] = 1
    cvat: CvatIdentity
    cache_folders: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    projects: dict[str, ProjectDefinition] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def ignore_retired_settings(cls, value: object) -> object:
        """Historical datasets and the override switch no longer configure any command."""
        if isinstance(value, dict):
            value = {key: item for key, item in value.items() if key != "local_overrides"}
            if isinstance(value.get("datasets"), dict):
                value.pop("datasets")
        return value

    @field_validator("cache_folders", mode="before")
    @classmethod
    def cache_folders_or_none(cls, value: object) -> object:
        """Read a null key as an empty list: no shared cache folder is configured."""
        return [] if value is None else value

    @field_validator("cache_folders")
    @classmethod
    def valid_cache_folders(cls, value: list[str]) -> list[str]:
        """Accept absolute, distinct, non-nested folders by path arithmetic alone."""
        return validate_cache_folders(value)

    def key_for_id(self, project_id: int) -> str | None:
        """Return the configuration key bound to a live CVAT identity."""
        return next((key for key, project in self.projects.items() if project.id == project_id), None)

    @model_validator(mode="after")
    def unique_projects(self) -> Self:
        """Require distinct project IDs, safe keys and unique publication destinations."""
        destinations = [
            (p.publication.clearml.project, p.publication.clearml.dataset)
            for p in self.projects.values()
            if p.publication is not None
        ]
        seen: set[tuple[str, str]] = set()
        for pair in destinations:
            if pair in seen:
                # Configuration errors print this text: it names the rule and no input value (ADR 0004).
                raise ValueError("ClearML destination pairs must be unique")
            seen.add(pair)
        ids = [p.id for p in self.projects.values()]
        if len(ids) != len(set(ids)):
            raise ValueError("CVAT project identities must be unique")
        for key in self.projects:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", key):
                raise ValueError("Project keys must be safe identifiers")
        return self
