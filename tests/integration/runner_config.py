"""Initialize the kept runner's editable CLI files after the live project is seeded."""

import os
from pathlib import Path

import yaml
from cvat_sdk.core.client import Client


def main() -> None:
    tag = os.environ["INTEGRATION_RUN_TAG"]
    host = os.environ["CVAT_HOST"]
    organization = os.environ["CVAT_ORGANIZATION"]
    with Client(host, check_server_version=False) as client:
        client.login((os.environ["CVAT_USERNAME"], os.environ["CVAT_PASSWORD"]))
        client.organization_slug = organization
        (project,) = [project for project in client.projects.list() if project.name == f"{tag} coco8-dev"]

    def publication(dataset: str) -> dict[str, object]:
        return {
            "clearml": {"project": tag, "dataset": dataset},
            "api_url": os.environ["CLASS_API_URL"],
            "s3_roots": [],
        }

    global_path = Path(os.environ["CVETA2_GLOBAL_CONFIG"])
    shared = {
        "schema_version": 1,
        "cvat": {"host": host, "organization": organization},
        "projects": {"seeded": {"id": project.id, "publication": publication("reviewed")}},
        "datasets": {
            "managed": {**publication("managed"), "sources": [{"name": "seed", "type": "cvat", "project": "seeded"}]}
        },
    }
    global_path.write_text(yaml.safe_dump(shared), encoding="utf-8")
    personal = {"schema_version": 1, "global_config": str(global_path), "cache": {"images_root": "/workspace/images"}}
    Path(os.environ["CVETA2_CONFIG"]).write_text(yaml.safe_dump(personal), encoding="utf-8")


if __name__ == "__main__":
    main()
