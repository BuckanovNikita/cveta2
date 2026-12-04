"""Versioned managed dataset definition stored in dataset.yaml."""

from collections.abc import Sequence
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from cveta2.domain.bundle.models import ImageRoots
from cveta2.domain.configuration.models import ClearMLDestination, PublicationSettings, has_url_userinfo
from cveta2.domain.errors import Cveta2Error


class ManagedDatasetError(Cveta2Error):
    """The local managed payload could not be read or interpreted."""


class ManagedRecord(BaseModel):
    """A strict persisted record that refuses unknown fields and coercion."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")


type SchemaVersion = Annotated[int, Field(ge=1, le=1)]
DEFINITION_VERSION = 2


def _current_layout(value: object) -> object:
    if value == 1 and not isinstance(value, bool):
        raise ValueError(
            "the retired tasks.yaml layout is no longer read; create the dataset again with cveta2 dataset init"
        )
    return value


type DefinitionVersion = Annotated[
    int, BeforeValidator(_current_layout), Field(ge=DEFINITION_VERSION, le=DEFINITION_VERSION)
]


class CvatProjectSource(ManagedRecord):
    """A CVAT project on the attached server."""

    type: Literal["cvat-project"]
    project_id: int = Field(gt=0)

    @property
    def identity(self) -> tuple[str, int]:
        """Identify this source independently of its position or observed state."""
        return self.type, self.project_id


class S3CsvSource(ManagedRecord):
    """One exact S3 object supplying annotation rows."""

    type: Literal["s3-csv"]
    uri: str

    @field_validator("uri")
    @staticmethod
    def exact_object(value: str) -> str:
        """Reject prefixes, credentials and signed or ambiguous object references."""
        parts = urlsplit(value)
        if (
            not value.startswith("s3://")
            or not parts.hostname
            or parts.netloc != parts.hostname
            or not parts.path
            or parts.path.endswith("/")
            or any(char in value for char in "?#")
            or has_url_userinfo(value)
        ):
            raise ValueError("Expected an exact s3://bucket/key object URI without credentials, query or fragment")
        return value

    @property
    def identity(self) -> tuple[str, str]:
        """Identify this source independently of its position or observed state."""
        return self.type, self.uri


type ManagedSource = Annotated[CvatProjectSource | S3CsvSource, Field(discriminator="type")]


def require_unique_sources(sources: Sequence[ManagedSource]) -> None:
    """Require each declared identity to occupy exactly one position."""
    if len({source.identity for source in sources}) != len(sources):
        raise ValueError("Duplicate source identity in sources")


class ManagedImageRoots(ImageRoots):
    """Cache directories observed by the producer and readable after relocation."""

    local_root: list[str] = Field()

    @field_validator("local_root")
    @staticmethod
    def absolute_directories(value: list[str]) -> list[str]:
        """Check portable path syntax without probing the publisher's filesystem."""
        if any(not (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()) for path in value):
            raise ValueError("Expected absolute project image-cache directories")
        if len(set(value)) != len(value):
            raise ValueError("Duplicate project image-cache directories")
        return value


class ManagedDefinition(ManagedRecord):
    """The ordered inputs, class API and publication destination."""

    format: Literal["cveta2-managed"]
    schema_version: DefinitionVersion
    clearml: ClearMLDestination
    api_url: str
    sources: list[ManagedSource] = Field(min_length=1)
    images: ManagedImageRoots

    @model_validator(mode="before")
    @classmethod
    def retired_frozen_classes(cls, data: object) -> object:
        """Refuse the classes block that publication used to compute, instead of an unknown-field error."""
        if isinstance(data, dict) and "classes" in data:
            raise ValueError(
                "dataset.yaml no longer holds frozen classes; class expectations live in classes.yaml, "
                "so remove the classes block"
            )
        return data

    @field_validator("api_url")
    @staticmethod
    def class_registry(value: str) -> str:
        """Apply the shared class API URL policy."""
        return PublicationSettings.public_class_api(value)

    @field_validator("sources")
    @staticmethod
    def ordered_sources(value: list[ManagedSource]) -> list[ManagedSource]:
        """Reject duplicate CVAT projects and S3 object URIs."""
        require_unique_sources(value)
        return value
