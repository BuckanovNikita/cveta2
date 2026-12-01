"""Observe an exact CSV object and read its version with S3 preconditions."""

from contextlib import closing
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from botocore.exceptions import BotoCoreError

from cveta2.adapters.files.managed_archives import read_managed_csv
from cveta2.adapters.s3.utils import S3_TRANSFER_ERRORS, make_s3_client, s3_retry
from cveta2.domain.managed.metadata import ManagedDatasetError, S3CsvSource
from cveta2.domain.managed.snapshot import ObservedObject

if TYPE_CHECKING:
    import pandas as pd


def _object_key(source: S3CsvSource) -> dict[str, str]:
    parts = urlsplit(source.uri)
    return {"Bucket": parts.netloc, "Key": parts.path[1:]}


def _identity(source: S3CsvSource, response: dict[str, object]) -> ObservedObject:
    version = response.get("VersionId")
    etag = response.get("ETag")
    return ObservedObject(
        type="s3-csv",
        uri=source.uri,
        version_id=version if isinstance(version, str) and version != "null" else None,
        etag=etag if isinstance(etag, str) else None,
    )


@s3_retry
def _head(source: S3CsvSource) -> ObservedObject:
    return _identity(source, make_s3_client().head_object(**_object_key(source)))


def inspect_object(source: S3CsvSource) -> ObservedObject:
    """Observe the object validator without transferring any annotation rows."""
    try:
        return _head(source)
    except (*S3_TRANSFER_ERRORS, BotoCoreError) as error:
        raise ManagedDatasetError(f"S3 HEAD failed for {source.uri} ({type(error).__name__})") from error


@s3_retry
def _read(source: ObservedObject) -> tuple[ObservedObject, bytes]:
    params = _object_key(source)
    if source.version_id:
        params["VersionId"] = source.version_id
    elif source.etag:
        params["IfMatch"] = source.etag
    response = make_s3_client().get_object(**params)
    with closing(response["Body"]) as body:
        data = body.read()
    return _identity(source, response), data


def read_object(source: ObservedObject) -> tuple[ObservedObject, "pd.DataFrame"]:
    """Record the identity of the bytes returned by the conditional GET."""
    try:
        observed, data = _read(source)
    except (*S3_TRANSFER_ERRORS, BotoCoreError) as error:
        raise ManagedDatasetError(f"S3 GET failed for {source.uri} ({type(error).__name__})") from error
    if source.version_id and source.version_id != observed.version_id:
        raise ManagedDatasetError(f"S3 returned a different version for {source.uri}. Retry the update.")
    if not source.version_id and source.etag and source.etag != observed.etag:
        raise ManagedDatasetError(f"S3 returned a different ETag for {source.uri}. Retry the update.")
    rows = read_managed_csv(data, source=source.uri)
    if "s3_image_path" in rows:
        bucket = urlsplit(source.uri).netloc
        rows["s3_image_path"] = [
            f"s3://{bucket}/{key}" if key and "://" not in key else key for key in rows["s3_image_path"]
        ]
    return observed, rows
