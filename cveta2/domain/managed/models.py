"""Versioned neutral contracts for shared configuration and source evidence."""

import hashlib
import json
import re
import warnings
from typing import Literal, Self, cast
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
from cveta2.domain.class_registry import ApiClass
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.models import LabelInfo
from cveta2.domain.paths import validate_sync_root


class ManagedError(Cveta2Error):
    """A managed definition, source, preparation or feedback cannot proceed."""


class MigrationRequired(ManagedError):  # noqa: N818 - actionable migration contract.
    """The personal configuration has an older layout; ``cveta2 setup --migrate-config`` migrates it."""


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

    @property
    def ignored_task_ids(self) -> frozenset[int]:
        """Task ids excluded from every source; the validator guarantees integers."""
        return frozenset(cast("int", entry["id"]) for entry in self.ignore)

    @property
    def silent_task_ids(self) -> frozenset[int]:
        """Ignored task ids whose ``silent: true`` suppresses the per-task warning."""
        return frozenset(cast("int", entry["id"]) for entry in self.ignore if entry.get("silent") is True)


class SourceDefinition(StrictModel):
    """A safe local source name and exactly one remote source reference."""

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    type: Literal["cvat", "s3-csv"]
    project: str | None = None
    uri: str | None = None

    @model_validator(mode="after")
    def source_reference(self) -> Self:
        """Reject ambiguous source types and unsafe S3 object references."""
        if self.type == "cvat":
            if not self.project or self.uri is not None:
                raise ValueError("CVAT source requires only a project reference")
        else:
            parts = urlsplit(self.uri or "")
            if (
                self.project is not None
                or parts.scheme != "s3"
                or not parts.netloc
                or any(c in parts.netloc for c in "@: \\")
                or parts.query
                or parts.fragment
                or not parts.path.endswith(".csv")
                or "\x00" in (self.uri or "")
                or any(p in {"", ".", ".."} for p in parts.path.removeprefix("/").split("/"))
            ):
                raise ValueError("S3 source requires an exact s3://bucket/key.csv URI")
        return self


class DatasetDefinition(StrictModel):
    """All portable policy needed to assemble one managed dataset."""

    sources: list[SourceDefinition] = Field(min_length=1)
    clearml: ClearMLDestination
    api_url: str = Field(min_length=1)
    s3_roots: list[str] = Field(default_factory=list)
    empty_classes: list[int] = Field(default_factory=list)

    @field_validator("api_url")
    @classmethod
    def public_class_api(cls, value: str) -> str:
        """Do not permit credential-bearing endpoints in portable policy."""
        return _public_http_url(value)

    @model_validator(mode="after")
    def unique_sources(self) -> Self:
        """One identity contributes once, even if given a second alias."""
        names = [s.name for s in self.sources]
        refs = [(s.type, s.project, s.uri) for s in self.sources]
        if len(set(names)) != len(names) or len(set(refs)) != len(refs):
            raise ValueError("Dataset source names and references must be unique")
        return self


class ProjectConfig(StrictModel):
    """The global file: authoritative team policy without credentials.

    Its only local paths are the shared cache folders (``cache_folders``).
    Readers see it merged with the user's local overrides of publication
    settings (see ``cveta2.domain.managed.overrides``) when ``local_overrides``
    allows them; no other personal value is ever merged into it.
    """

    schema_version: Literal[1] = 1
    local_overrides: bool = Field(default=False, exclude_if=lambda value: not value)
    cvat: CvatIdentity
    cache_folders: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    projects: dict[str, ProjectDefinition] = Field(default_factory=dict)
    datasets: dict[str, DatasetDefinition] = Field(default_factory=dict)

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
    def references(self) -> Self:
        """Reject unknown project references and duplicate destination pairs."""
        destinations = [(d.clearml.project, d.clearml.dataset) for d in self.datasets.values()]
        destinations += [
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
        for key in (*self.projects, *self.datasets):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", key):
                raise ValueError("Project and dataset keys must be safe identifiers")
        for dataset in self.datasets.values():
            for source in dataset.sources:
                if source.type == "cvat" and source.project not in self.projects:
                    raise ValueError("Unknown shared project in a dataset source")
        return self


class TaskSnapshot(StrictModel):
    """Live freshness and original per-task evidence, including empty tasks."""

    id: int = Field(ge=0)
    updated_date: str
    completed: bool
    tables: dict[str, str] = Field(default_factory=dict)


class SourceSnapshot(StrictModel):
    """Source evidence before transformation or training filtering."""

    name: str
    type: Literal["cvat", "s3-csv"]
    project_id: int | None = None
    tasks: dict[str, TaskSnapshot] = Field(default_factory=dict)
    labels_fingerprint: str = ""
    labels: list[LabelInfo] | None = Field(default=None, exclude_if=lambda value: value is None)
    tables: dict[str, str] = Field(default_factory=dict)
    uri: str | None = None
    content_hash: str | None = None
    etag: str | None = None
    version_id: str | None = None
    fetched: list[int] = Field(default_factory=list)
    reused: list[int] = Field(default_factory=list)
    # Tasks without uploaded data: not read, so absent from ``tasks``. Omitted
    # when empty, so snapshots without such tasks serialize as before.
    skipped: list[int] = Field(default_factory=list, exclude_if=lambda value: not value)


class ManagedSnapshot(StrictModel):
    """Complete source evidence stored inside the published tasks YAML."""

    format_version: Literal[1] = 1
    definition_hash: str
    registry_hash: str
    registry: list[ApiClass] | None = Field(default=None, exclude_if=lambda value: value is None)
    # The CVAT server the tasks were fetched from; their IDs mean nothing on another one.
    cvat: CvatIdentity | None = Field(default=None, exclude_if=lambda value: value is None)
    parent_id: str | None = None
    sources: list[SourceSnapshot]
    assignments: dict[str, Literal["train", "val", "test"]] = Field(default_factory=dict)
    image_hashes: dict[str, str] = Field(default_factory=dict)


class ManagedMetadata(StrictModel):
    """Portable resolved policy, not a reference to a personal configuration."""

    format_version: Literal[1] = 1
    name: str
    definition_hash: str
    definition: DatasetDefinition
    cvat: CvatIdentity
    assignments: dict[str, Literal["train", "val", "test"]] = Field(default_factory=dict)

    @field_validator("definition", mode="before")
    @classmethod
    def legacy_overlaps(cls, value: object) -> object:
        """Earlier published versions carry the removed ``overlaps`` policy; it no longer applies."""
        if isinstance(value, dict) and "overlaps" in value:
            return {key: item for key, item in value.items() if key != "overlaps"}
        return value


def dataset_definition(config: ProjectConfig, name: str) -> DatasetDefinition:
    """Resolve one named managed dataset or fail with an actionable error."""
    try:
        return config.datasets[name]
    except KeyError as error:
        raise ManagedError(f"Unknown managed dataset: {name}") from error


def _digest(content: object) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def source_fingerprint(config: ProjectConfig, definition: DatasetDefinition) -> str:
    """Bind a fetched snapshot to exactly what fetch read, independently of source order.

    Covers the CVAT server identity and, per source, its name, type, resolved
    CVAT project id with its ignored task ids, and S3 object URI. Project keys,
    display names, ignore bookkeeping (name, description, silent) and legacy
    image/cache settings do not change the captured evidence. Preparation and
    publication compare it to reject a snapshot fetched for another definition;
    fetch reuse is decided per source and does not depend on this hash while
    the previous CVAT identity is known.
    """
    sources: list[dict[str, object]] = []
    for source in sorted(definition.sources, key=lambda item: item.name):
        project = config.projects[source.project] if source.project is not None else None
        sources.append(
            {
                "name": source.name,
                "type": source.type,
                "project_id": project.id if project is not None else None,
                "ignored": sorted(project.ignored_task_ids) if project is not None else [],
                "uri": source.uri,
            }
        )
    return _digest({"cvat": config.cvat.model_dump(mode="json"), "sources": sources})


def definition_fingerprint(config: ProjectConfig, definition: DatasetDefinition) -> str:
    """Bind the source fingerprint and every policy prepare applies or publishes.

    Order-free lists are normalized, so reordering roots or classes keeps the
    hash. Source order is policy: the first listed source wins an overlap that
    no task ID decides.
    """
    policy: dict[str, object] = {
        "source": source_fingerprint(config, definition),
        "clearml": definition.clearml.model_dump(mode="json"),
        "api_url": definition.api_url,
        "s3_roots": sorted(set(definition.s3_roots)),
        "empty_classes": sorted(set(definition.empty_classes)),
        "source_order": [source.name for source in definition.sources],
    }
    return _digest(policy)
