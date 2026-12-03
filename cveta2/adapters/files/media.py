"""Local path identity and cached image inspection at the filesystem boundary."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, UnidentifiedImageError

from cveta2.domain.configuration.models import looks_like_url
from cveta2.domain.verification.cells import is_missing
from cveta2.domain.verification.models import (
    Issue,
    MediaInspection,
    MediaRowFact,
    Profile,
    ValidationOptions,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO

    import pandas as pd

_URI_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
type ImageReader = Callable[[Path], tuple[tuple[int, int], str | None]]


def resolve_image_path(name: str, value: object, options: ValidationOptions) -> Path | None:
    """Resolve explicitly local paths; roots fill only absent path cells."""
    if isinstance(value, (str, Path)) and str(value):
        raw = str(value)
        if _URI_SCHEME.match(raw) and not Path(raw).drive:
            return None
        path = Path(raw).expanduser()
    elif options.image_root is not None:
        if _URI_SCHEME.match(name) or _URI_SCHEME.match(str(options.image_root)):
            return None
        path = options.image_root.expanduser() / name
    else:
        return None
    if not path.is_absolute():
        path = (options.base_dir or Path.cwd()).expanduser() / path
    return path.resolve()


def read_image_details(source: Path | BinaryIO) -> tuple[tuple[int, int], str | None]:
    """Decode the image and return its original oriented size and file format."""
    with Image.open(source) as image:
        width, height = image.size
        if image.getexif().get(274) in (5, 6, 7, 8):
            width, height = height, width
        image.load()
        return (width, height), image.format


type _Details = tuple[tuple[int, int] | None, str | None, Exception | None]
_HIDDEN_PATH = "image_path is not printed: it looks like a URL"


def _read_details(path: Path, read_image: ImageReader) -> _Details:
    try:
        size, image_format = read_image(path)
    except (
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        ValueError,
        SyntaxError,
    ) as error:
        return None, None, error
    else:
        return size, image_format, None


def _media_issue(path: Path, error: Exception, *, hidden: bool) -> tuple[str, str]:
    """Code and message of an image that cannot be read.

    A path resolved from a URL-shaped cell may hold a secret; the OS error
    repeats the path, so only the error's class is named then.
    """
    missing = isinstance(error, FileNotFoundError)
    code = "media_missing" if missing else "media_unreadable"
    if hidden:
        lead = "Image does not exist" if missing else "Cannot read image"
        return code, f"{lead} ({_HIDDEN_PATH}): {type(error).__name__}"
    return code, f"Image does not exist: {path}: {error}" if missing else f"Cannot read image {path}: {error}"


def _url_shaped_source(value: object, options: ValidationOptions) -> bool:
    """Whether the path of a row comes from a URL-shaped cell, or from a URL-shaped image root for an empty cell."""
    if isinstance(value, (str, Path)) and str(value):
        return looks_like_url(str(value))
    return options.image_root is not None and looks_like_url(str(options.image_root))


def inspect_images(
    frame: pd.DataFrame,
    *,
    profile: Profile,
    options: ValidationOptions,
    read_image: ImageReader = read_image_details,
) -> MediaInspection:
    """Resolve every row and inspect each canonical file once when requested."""
    facts: list[MediaRowFact] = []
    cache: dict[Path, _Details] = {}
    if not frame.columns.is_unique or "image_name" not in frame:
        return MediaInspection()
    for position, row in enumerate(frame.to_dict(orient="records")):
        name = row["image_name"]
        value = row.get("image_path")
        issues: list[Issue] = []
        path = None
        hidden = _url_shaped_source(value, options)
        try:
            path = resolve_image_path(str(name), value, options)
            if path is None and not is_missing(value):
                issues.append(
                    Issue(
                        code="invalid_local_path",
                        message="image_path must be a local path, not a remote URI.",
                        row_position=position,
                        columns=("image_path",),
                    )
                )
            if path is not None and isinstance(name, str) and path.name != name:
                issues.append(
                    Issue(
                        code="path_name_mismatch",
                        message="Image name does not match the resolved path basename.",
                        row_position=position,
                        columns=("image_path",),
                    )
                )
        except (OSError, RuntimeError, ValueError) as error:
            issues.append(
                Issue(
                    code="invalid_local_path",
                    message=(
                        f"Cannot resolve local image path ({_HIDDEN_PATH}): {type(error).__name__}"
                        if hidden
                        else f"Cannot resolve local image path: {error}"
                    ),
                    row_position=position,
                    columns=("image_path",),
                )
            )
        size, image_format = None, None
        shape = row.get("instance_shape")
        deleted = profile == "cveta2" and isinstance(shape, str) and shape == "deleted"
        if options.check_images and not deleted:
            if path is None:
                issues.append(
                    Issue(
                        code="media_unreadable",
                        message=("No local image path is available; remote URIs are not read."),
                        row_position=position,
                        columns=("image_path",),
                    )
                )
            else:
                if path not in cache:
                    cache[path] = _read_details(path, read_image)
                size, image_format, failure = cache[path]
                if failure is not None:
                    code, message = _media_issue(path, failure, hidden=hidden)
                    issues.append(
                        Issue(
                            code=code,
                            message=message,
                            row_position=position,
                            columns=("image_path",),
                        )
                    )
        facts.append(
            MediaRowFact(
                position,
                str(path) if path is not None else None,
                size,
                image_format,
                tuple(issues),
            )
        )
    return MediaInspection(tuple(facts))


class LocalMediaInspector:
    """Inject filesystem inspection into application orchestration."""

    def inspect(self, frame: pd.DataFrame, *, profile: Profile, options: ValidationOptions) -> MediaInspection:
        """Read canonical path and optional decoded image facts."""
        return inspect_images(frame, profile=profile, options=options)
