"""Identity of a ClearML version and portable checkout bookkeeping."""

from pathlib import PureWindowsPath
from typing import Literal

from pydantic import Field

from cveta2.domain.configuration.models import ClearMLDestination
from cveta2.domain.managed.metadata import FrozenClass, ManagedDatasetError, ManagedRecord, SchemaVersion


def parse_reference(reference: str) -> ClearMLDestination:
    """Split PROJECT[/SUBPROJECT...]/DATASET at its final slash."""
    project, separator, name = reference.rpartition("/")
    if not separator or any(not part.strip() or part in {".", ".."} for part in reference.split("/")):
        raise ManagedDatasetError("Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.")
    if not is_directory_name(name) or "\\" in project or not project.isprintable():
        raise ManagedDatasetError("Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.")
    return ClearMLDestination(project=project, dataset=name)


def is_directory_name(name: str) -> bool:
    """Check that a dataset name can select a local child directory."""
    return bool(
        name.strip()
        and name not in {".", ".."}
        and name.isprintable()
        and "/" not in name
        and "\\" not in name
        and not PureWindowsPath(name).drive
    )


class CheckoutReceipt(ManagedRecord):
    """The downloaded version itself, separate from its historical parent."""

    format: Literal["cveta2-managed-checkout"] = "cveta2-managed-checkout"
    schema_version: SchemaVersion = 1
    version_id: str = Field(min_length=1)
    project: str = Field(min_length=1)
    dataset: str = Field(min_length=1)
    published_classes: dict[str, FrozenClass] | None = None
