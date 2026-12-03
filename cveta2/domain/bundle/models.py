"""Typed dataset bundle, policy and orchestration records."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Literal, TypeGuard
from urllib.parse import urlsplit

import pandas as pd
from detection_dataset_contract import SCHEMA_VERSION
from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from cveta2.domain.class_registry import ApiClass as ApiClass  # noqa: PLC0414 - preserve the existing model import.
from cveta2.domain.configuration.models import ClearMLDestination, has_url_userinfo, is_url_root, looks_like_url
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.verification.models import ValidationResult


class UploadError(Cveta2Error):
    """An actionable input, configuration or publication failure."""


URL_ROOT_REFUSAL = "Local root must be a directory path, not a URL"
"""The refusal of a local root that is a URL: any ``://``, or a network path with userinfo."""


def is_local_image_path(value: object) -> TypeGuard[str]:
    """Say whether an ``image_path`` cell is an absolute local path that may be printed and looked at."""
    return (
        isinstance(value, str)
        and bool(value)
        and "\x00" not in value
        and PurePath(value).is_absolute()
        and not looks_like_url(value)
    )


def image_path_error(value: object, row: int) -> UploadError:
    """Refuse an ``image_path`` cell that is not an absolute local path.

    A local path is printed: it finds the row faster than its number. A cell
    that is not a string or looks like a URL may hold a secret, so it is named
    by *row* (counted with the header) instead.
    """
    shown = repr(value) if isinstance(value, str) and not looks_like_url(value) else f"image_path, row {row}"
    return UploadError(f"Upload image_path must be an absolute local path: {shown}")


def refuse_url_roots(roots: Sequence[str], where: str) -> None:
    """Refuse a local root that is a URL, naming its entry in *where*; the value may hold a secret."""
    for entry, root in enumerate(roots, 1):
        if is_url_root(root):
            raise UploadError(f"{URL_ROOT_REFUSAL}: {where} entry {entry}")


class MissingImageFilesError(UploadError):
    """Missing local images with every affected path retained for diagnostics."""

    def __init__(self, message: str, paths: tuple[str, ...]) -> None:
        """Retain the complete path list beside the concise public error."""
        super().__init__(message)
        self.paths = paths


class UploadCancelled(Cveta2Error):  # noqa: N818 - cancellation contract name.
    """The user declined a required decision or closed interactive input."""


class ClassInfo(BaseModel):
    """Persisted class identity, exclusion policy and obsolete names."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    prod_id: int
    empty: bool = False
    alt_names: list[str] = Field(default_factory=list)

    @field_validator("alt_names")
    @staticmethod
    def nonempty_aliases(value: list[str]) -> list[str]:
        """Reject empty historical labels."""
        if any(not name for name in value):
            raise ValueError("Class aliases must be nonempty strings")
        return value


class ImageRoots(BaseModel):
    """Independent local directories and S3 prefixes; no implied mirroring."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    local_root: list[str] = Field(default_factory=list)
    s3_root: list[str] = Field(default_factory=list)


class DatasetMetadata(BaseModel):
    """Portable serialized bundle contract, without authentication secrets."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    clearml: ClearMLDestination | None = Field(default=None, exclude_if=lambda value: value is None)
    # An absent version identifies historical metadata. Writers set the current version explicitly.
    schema_version: int | None = Field(default=None, exclude_if=lambda value: value is None)
    api_url: str
    classes: dict[str, ClassInfo]
    images: ImageRoots = Field(default_factory=ImageRoots)

    @field_validator("schema_version")
    @staticmethod
    def supported_version(value: int | None) -> int:
        """Accept only the current integer when the input supplies a version."""
        if value != SCHEMA_VERSION:
            raise ValueError("Unsupported dataset schema_version")
        return value

    @field_serializer("clearml")
    @staticmethod
    def compact_clearml(value: ClearMLDestination | None) -> dict[str, str] | None:
        """Write only the destination keys that are set: no ``output_uri: null``."""
        return None if value is None else value.model_dump(exclude_none=True)

    @field_validator("api_url")
    @staticmethod
    def public_http_url(value: str) -> str:
        """Require a public HTTP URL without embedded credentials."""
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("api_url must be an HTTP(S) URL")
        # urlsplit misses a password that holds ``/``, ``?`` or ``#``; the shared rule does not.
        if has_url_userinfo(value):
            raise ValueError("api_url must not contain credentials")
        return value

    @field_validator("classes")
    @staticmethod
    def nonempty_class_names(value: dict[str, ClassInfo]) -> dict[str, ClassInfo]:
        """Reject empty canonical class labels."""
        if any(not name for name in value):
            raise ValueError("Class names must be nonempty")
        return value


class TaskManifest(BaseModel):
    """Task IDs supported by the fetch evidence and final clean annotations."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    included: list[int]
    obsolete: list[int]


@dataclass(frozen=True)
class ClassMarkChange:
    """One class whose exclusion mark differs from the previous classes."""

    prod_id: int
    name: str
    empty: bool


@dataclass(frozen=True)
class ClassChange:
    """One added identity or canonical name transition."""

    kind: Literal["added", "renamed"]
    prod_id: int
    name: str
    old_name: str | None = None


@dataclass(frozen=True)
class ClassUpdate:
    """Reconciled identities and reviewable registry changes."""

    classes: dict[str, ClassInfo]
    changes: tuple[ClassChange, ...]


@dataclass(frozen=True)
class FetchTables:
    """Original four-table fetch evidence."""

    dataset: pd.DataFrame
    obsolete: pd.DataFrame
    in_progress: pd.DataFrame
    deleted: pd.DataFrame


@dataclass(frozen=True)
class BundleValidation:
    """Training-policy result with original broken-image evidence."""

    result: ValidationResult
    broken_images: pd.DataFrame
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True)
class DatasetParent:
    """Finalized remote lineage and locally downloaded metadata."""

    dataset_id: str
    project: str
    name: str
    version: str | None
    metadata_path: Path | None


@dataclass(frozen=True)
class Publication:
    """Verified finalized child identity."""

    dataset_id: str
    version: str | None
