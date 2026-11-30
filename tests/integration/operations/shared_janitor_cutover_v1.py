"""Patch the deployed shared scanner on docker-desktop using a guarded JSON Patch."""

import argparse
import hashlib
import json
import subprocess
import sys

BASE = "c2ee5a921d76ef979ded4abd0ab0bc0ebe065968dc2524f0c2831b6b2da77fb5"
ANCHOR = '        status = item.get("status") or {}\n'
EXCLUSION = (
    '        if name == "cveta2-coordination" or (metadata.get("labels") or {}).get(\n'
    '            "app.kubernetes.io/part-of"\n'
    '        ) == "cveta2-integration":\n'
    "            continue\n"
)
COMMAND = [
    "kubectl",
    "--context",
    "docker-desktop",
    "--request-timeout=10s",
    "-n",
    "infra-janitor",
]
TARGET = ["configmap", "janitor-program"]


def digest(source: str) -> str:
    return hashlib.sha256(source.encode()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("apply", "verify", "rollback"))
    args = parser.parse_args()
    result = subprocess.check_output([*COMMAND, "get", *TARGET, "-o", "json"], timeout=15)  # noqa: S603
    config = json.loads(result)
    source = config["data"]["janitor.py"]
    original = source.replace(EXCLUSION, "", 1)
    if digest(original) != BASE or original.count(ANCHOR) != 1:
        raise SystemExit("Unexpected shared janitor source. Review the deployed program before migrating.")
    updated = original.replace(ANCHOR, EXCLUSION + ANCHOR, 1)
    if source not in (original, updated):
        raise SystemExit("Unexpected exclusion placement in deployed source.")
    if args.action == "verify":
        if source != updated:
            raise SystemExit("Exclusion is absent.")
    else:
        desired = updated if args.action == "apply" else original
        if desired != source:
            patch = [
                {"op": "test", "path": "/metadata/uid", "value": config["metadata"]["uid"]},
                {"op": "test", "path": "/metadata/resourceVersion", "value": config["metadata"]["resourceVersion"]},
                {"op": "replace", "path": "/data/janitor.py", "value": desired},
            ]
            subprocess.run(  # noqa: S603 - fixed command and guarded JSON patch
                [*COMMAND, "patch", *TARGET, "--type=json", "-p", json.dumps(patch)],
                check=True,
                timeout=15,
            )
            source = desired
    sys.stdout.write(f"Shared janitor source SHA-256 {digest(source)}\n")


if __name__ == "__main__":
    main()
