"""Read exact external image objects for managed publication verification."""

from urllib.parse import urlsplit

from cveta2.adapters.s3.errors import S3_FAILURES
from cveta2.adapters.s3.utils import S3_TRANSFER_ERRORS, make_s3_client, s3_get_bytes
from cveta2.domain.managed.metadata import ManagedDatasetError


def read_external_image(uri: str) -> bytes:
    """Read the exact bucket/key using the standard configured S3 client."""
    parts = urlsplit(uri)
    try:
        return s3_get_bytes(make_s3_client(), parts.netloc, parts.path.removeprefix("/"))
    except (*S3_FAILURES, *S3_TRANSFER_ERRORS) as error:
        raise ManagedDatasetError(f"Cannot read S3 image ({type(error).__name__}).") from error
