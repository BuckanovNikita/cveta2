"""Validated settings without configuration discovery or loading effects."""

from pydantic import BaseModel, ConfigDict, field_validator

from cveta2.domain.paths import validate_sync_root


def _none_if_falsy(value: object) -> object:
    """Coerce falsy YAML values (``""`` / ``0`` / ``null``) to None, else str."""
    return str(value) if value else None


class CacheProjectSettings(BaseModel):
    """Team-owned cache policy of one project; validation refuses an unknown keyword.

    ``ignored_prefix`` is the leading part of S3 keys stripped on local
    save (the remainder keeps its subfolders).  ``task_cache_s3`` points the
    shared task cache at an explicit ``s3://bucket/prefix`` (or a bare
    prefix within the project bucket).  Cache directories come only from
    the global ``cache_folders`` list.
    """

    model_config = ConfigDict(extra="forbid")

    ignored_prefix: str | None = None
    task_cache_s3: str | None = None

    none_if_falsy = field_validator("ignored_prefix", "task_cache_s3", mode="before")(_none_if_falsy)

    _parsable_task_cache_s3 = field_validator("task_cache_s3")(staticmethod(validate_sync_root))


class IgnoredTask(BaseModel):
    """A single ignored task entry (id + cached name + optional description)."""

    id: int
    name: str
    description: str = ""
    silent: bool = False
