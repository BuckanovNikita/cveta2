"""Shared cache folders: validation of the ``cache_folders`` key and the layout inside a folder.

Everything here is path arithmetic on strings and ``PurePosixPath``; nothing
touches the filesystem. A shared cache folder holds images under
``images/<organization>/<project name>.<project ID>`` and saved annotations
under ``task_annotations/v<schema version>/project_<project ID>``.
"""

from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Final

from cveta2.domain.cache import CACHE_SCHEMA_VERSION

CACHE_FOLDERS_KEY: Final = "cache_folders"
IMAGES_SUBDIR: Final = "images"
TASKS_SUBDIR: Final = "task_annotations"


def cache_folder_key(value: str) -> PurePosixPath:
    """Return the comparison form of an entry: ``/a/``, ``//a`` and ``/a//`` are all ``/a``."""
    return PurePosixPath("/" + "/".join(part for part in value.split("/") if part))


def validate_cache_folders(values: Sequence[str]) -> list[str]:
    """Return *values* as written, or raise ``ValueError`` that names no entry.

    The raw strings are checked: ``PurePosixPath`` would drop a ``.`` component
    before it could be refused.
    """
    for value in values:
        if not value.startswith("/") or any(part in {".", ".."} for part in value.split("/")):
            raise ValueError(
                "cache_folders entries must be absolute paths without a leading '~' and without '.' or '..' components"
            )
    keys = [cache_folder_key(value) for value in values]
    if PurePosixPath("/") in keys:
        # "$CACHE_DIR/" with the variable unset: every command would then use the top of the filesystem.
        raise ValueError("cache_folders entries must not be the filesystem root")
    for index, outer in enumerate(keys):
        # Equal keys are relative to one another, so one test covers duplicates and nesting.
        if any(inner.is_relative_to(outer) for position, inner in enumerate(keys) if position != index):
            raise ValueError("cache_folders entries must be distinct and must not contain one another")
    return list(values)


def encode_cache_component(name: str) -> str:
    """Return *name* as one safe directory name, percent-encoding what a path would interpret."""
    safe = name.replace("%", "%25").replace("/", "%2F").replace("\\", "%5C").replace("\x00", "%00")
    if safe in {"", ".", ".."}:
        safe = "%empty" if not safe else safe.replace(".", "%2E")
    return safe


def project_images_relpath(organization: str, project_name: str, project_id: int) -> PurePosixPath:
    """Return the image directory of a project inside a folder; ``""`` is the personal workspace."""
    return (
        PurePosixPath(IMAGES_SUBDIR)
        / encode_cache_component(organization)
        / f"{encode_cache_component(project_name)}.{project_id}"
    )


def project_tasks_relpath(project_id: int, schema_version: int = CACHE_SCHEMA_VERSION) -> PurePosixPath:
    """Return the saved-annotation directory of a project inside a folder."""
    return PurePosixPath(TASKS_SUBDIR) / f"v{schema_version}" / f"project_{project_id}"
