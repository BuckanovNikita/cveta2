"""Local path coverage and independent S3-reference containment checks."""

import os
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
from loguru import logger

from cveta2.domain.bundle.models import ImageRoots, UploadError, image_path_error
from cveta2.domain.configuration.models import looks_like_url
from cveta2.domain.verification.cells import is_missing


def absolute_image_path(value: object, row: int) -> Path:
    """Require an explicit absolute local path before resolving symlinks; *row* names a refused cell."""
    if not isinstance(value, str) or not value or "\x00" in value or not Path(value).is_absolute():
        raise image_path_error(value, row)
    try:
        return Path(value).resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise UploadError(f"Cannot resolve image_path {value!r}: {error}") from error


def _s3_parts(value: str, where: str, *, root: bool = False) -> tuple[str, tuple[str, ...]]:
    """Split an S3 URL into bucket and key parts.

    A rejected value may hold credentials, so errors name *where* it came from and never the value.
    """
    try:
        parsed = urlsplit(value)
    except ValueError as error:
        raise UploadError(f"Invalid S3 path: {where}") from error
    # Exactly one leading slash is the URI delimiter. Any further separator is
    # part of the object key and must not be normalized across an approved prefix.
    key = parsed.path.removeprefix("/")
    if root:
        key = key.removesuffix("/")
    parts = tuple(key.split("/")) if key else ()
    if (
        parsed.scheme != "s3"
        or not parsed.netloc
        or any(character in parsed.netloc for character in "@: \\")
        or parsed.query
        or parsed.fragment
        or "\x00" in value
        or "\\" in parsed.path
        or (not root and not key)
        or parsed.path.startswith("//")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise UploadError(f"Expected an S3 bucket/prefix without traversal or credentials: {where}")
    return parsed.netloc, parts


def _holds_row(frame: pd.DataFrame, root: str) -> bool:
    """Whether an absolute ``image_path`` of *frame* lies under *root*, in any spelling of the two.

    The root is unavailable, so nothing below it can be looked at: the root
    and each path are compared as written and with their symlinks resolved
    as far as they exist. A row that names the real location of a root
    spelled through a link (also a link whose target is gone), or the other
    way round, is therefore held by that root. A frame without a unique
    ``image_path`` column holds no rows. A root whose ``~`` cannot be
    expanded counts as holding one, so its error is reported.
    """
    if "image_path" not in frame or not frame.columns.is_unique:
        return False
    try:
        base = Path(root).expanduser()
    except RuntimeError:
        return True
    bases = {base.absolute(), Path(os.path.realpath(base))}
    return any(
        path.is_relative_to(spelling)
        for value in frame["image_path"]
        if isinstance(value, str) and "\x00" not in value and Path(value).is_absolute()
        for path in (Path(value), Path(os.path.realpath(value)))
        for spelling in bases
    )


class LocalRoots:
    """Filesystem checks own canonicalization; S3 checks perform no remote effects."""

    def check_local_root(self, root: str) -> str:
        """Resolve and verify one accessible local root.

        A root shaped like a URL may hold a secret: it is refused unnamed
        before any file access, whose error would print it. Callers that know
        where it came from refuse it first with ``refuse_url_roots``.
        """
        if looks_like_url(root):
            raise UploadError("Local root must be a directory path, not a URL")
        try:
            if not root or "\x00" in root:
                raise UploadError("Local roots must be nonempty directory paths")
            path = Path(root).expanduser().resolve(strict=True)
            if not path.is_dir():
                raise UploadError(f"Local root is not a directory: {root!r}")
            if not os.access(path, os.R_OK | os.X_OK):
                raise UploadError(f"Cannot access local root: {root!r}")
            # Opening a directory proves access even when no retained image uses it.
            with os.scandir(path) as entries:
                next(entries, None)
        except (OSError, RuntimeError, ValueError) as error:
            raise UploadError(f"Cannot use local root {root!r}: {error}") from error
        return str(path)

    def usable_local_roots(self, frame: pd.DataFrame, roots: Sequence[str]) -> list[str]:
        """Return the canonical paths of the roots available on this machine, in input order.

        An unavailable root is skipped with one warning when no row's
        ``image_path`` lies under it. An unavailable root that holds a row, an
        empty root, one with a NUL byte and one shaped like a URL raise as
        ``check_local_root`` does.
        """
        usable: list[str] = []
        for root in roots:
            try:
                usable.append(self.check_local_root(root))
            except UploadError:
                if not root or "\x00" in root or looks_like_url(root) or _holds_row(frame, root):
                    raise
                logger.warning(
                    f"Локальный корень {root} недоступен на этой машине, "
                    "а image_path ни одной строки в нём нет — корень пропущен."
                )
        return usable

    def uncovered_paths(self, frame: pd.DataFrame, roots: ImageRoots) -> list[str]:
        """Find canonical paths outside independently approved local roots."""
        approved = [Path(root) for root in self.usable_local_roots(frame, roots.local_root)]
        if "image_path" not in frame or not frame.columns.is_unique:
            raise UploadError("Upload CSV must have a unique image_path column")
        uncovered: dict[str, None] = {}
        for row, value in enumerate(frame["image_path"], 2):
            path = absolute_image_path(value, row)
            if not any(path.is_relative_to(root) for root in approved):
                uncovered[str(path)] = None
        return list(uncovered)

    def missing_files(self, frame: pd.DataFrame) -> list[str]:
        """List each distinct absolute ``image_path`` that is not a regular file, in row order.

        Empty, relative or malformed values are left to ``absolute_image_path``,
        which ``uncovered_paths`` applies to every row.
        """
        if "image_path" not in frame or not frame.columns.is_unique:
            return []
        missing: dict[str, None] = {}
        for value in frame["image_path"]:
            if not isinstance(value, str) or not value or "\x00" in value or not Path(value).is_absolute():
                continue
            if value not in missing and not Path(value).is_file():
                missing[value] = None
        return list(missing)

    def check_s3_paths(self, frame: pd.DataFrame, roots: ImageRoots) -> None:
        """Require each remote key to identify one approved bucket and prefix."""
        approved = [
            _s3_parts(root, f"images.s3_root entry {entry}", root=True) for entry, root in enumerate(roots.s3_root, 1)
        ]
        if not frame.columns.is_unique:
            raise UploadError("Upload CSV columns must be unique")
        if "s3_image_path" not in frame:
            return
        for row, value in enumerate(frame["s3_image_path"], 2):
            if is_missing(value):
                continue
            where = f"s3_image_path, row {row}"
            if not isinstance(value, str):
                raise UploadError(f"S3 image path must be a string: {where}")
            if value.startswith("s3://"):
                bucket, key = _s3_parts(value, where)
                matches = {owner for owner, prefix in approved if bucket == owner and key[: len(prefix)] == prefix}
            else:
                # Existing cveta2 exports use bucket-relative object keys. Resolve
                # only through approved prefixes and reject ambiguous buckets.
                _, key = _s3_parts(f"s3://placeholder/{value}", where)
                matches = {owner for owner, prefix in approved if key[: len(prefix)] == prefix}
            if len(matches) != 1:
                raise UploadError(f"S3 image path is outside approved S3 roots: {where}")
