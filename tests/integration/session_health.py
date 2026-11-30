"""Read-only client probes for a seeded session, on the host or in its runner."""

import argparse
import json
import os
import sys
from typing import TYPE_CHECKING

import boto3
import requests
from botocore.config import Config
from cvat_sdk.core.client import Client

if TYPE_CHECKING:
    from collections.abc import Callable


def cvat() -> None:
    if os.getenv("CVETA2_SESSION_PROBE_RUNNER"):
        host, organization = os.environ["INTEGRATION_CVAT_HOST"], os.environ["INTEGRATION_CVAT_ORGANIZATION"]
        login = (os.environ["CVAT_USERNAME"], os.environ["CVAT_PASSWORD"])
    else:
        host, organization = os.environ["CVAT_INTEGRATION_HOST"], os.environ["CVAT_INTEGRATION_ORG"]
        login = (os.environ["CVAT_INTEGRATION_USER"], os.environ["CVAT_INTEGRATION_PASSWORD"])
    with Client(host, check_server_version=False) as client:
        client.login(login)
        client.organization_slug = organization
        name = os.environ["INTEGRATION_RUN_TAG"] + " coco8-dev"
        (_project,) = [project for project in client.projects.list() if project.name == name]


def registry(expected: str) -> None:
    response = requests.get(os.environ["CLASS_API_URL"], timeout=8)
    response.raise_for_status()
    if response.json() != json.loads(expected):
        raise ValueError("unexpected class registry payload")


def minio() -> None:
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL"],
        config=Config(connect_timeout=5, read_timeout=5, retries={"total_max_attempts": 1}),
    )
    bucket = os.environ["INTEGRATION_RUN_TAG"]
    objects = s3.list_objects_v2(Bucket=bucket, MaxKeys=1)["Contents"]
    body = s3.get_object(Bucket=bucket, Key=objects[0]["Key"], Range="bytes=0-0")["Body"]
    try:
        if len(body.read()) != 1:
            raise ValueError("empty seeded object")
    finally:
        body.close()


def clearml_api() -> str:
    response = requests.get(
        os.environ["CLEARML_API_HOST"] + "/auth.login",
        auth=(os.environ["CLEARML_API_ACCESS_KEY"], os.environ["CLEARML_API_SECRET_KEY"]),
        timeout=8,
    )
    response.raise_for_status()
    token = response.json()["data"]["token"]
    if not isinstance(token, str) or not token:
        raise ValueError("missing authentication token")
    return token


def clearml_files(token: str) -> None:
    # An authenticated lookup under a read-only, session-specific missing path
    # exercises file authorization and routing without uploading a probe file.
    path = "/cveta2-health-probe-" + os.environ["INTEGRATION_RUN_TAG"]
    response = requests.get(
        os.environ["CLEARML_FILES_HOST"] + path,
        headers={"Authorization": f"Bearer {token}"},
        timeout=8,
        allow_redirects=False,
    )
    if response.status_code != 404:
        raise ValueError("unexpected file lookup response")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("registry")
    parser.add_argument("--runner", action="store_true")
    args = parser.parse_args()
    if args.runner:
        os.environ["CVETA2_SESSION_PROBE_RUNNER"] = "1"
    probes: dict[str, Callable[[], None]] = {
        "cvat": cvat,
        "class-api": lambda: registry(args.registry),
        "minio": minio,
    }
    token = ""

    def login() -> None:
        nonlocal token
        token = clearml_api()

    probes["clearml-api"] = login
    probes["clearml-files"] = lambda: clearml_files(token)
    for service, probe in probes.items():
        try:
            probe()
        except Exception:  # noqa: BLE001 - SDK exceptions can echo secrets.
            sys.stderr.write(service + "\n")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
