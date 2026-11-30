"""Bounded evidence retained outside the integration namespace."""

import json
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tests.integration.lifecycle import Session


def capture(session: "Session", stage: str) -> None:
    from tests.integration.lifecycle import kubectl

    deadline = time.monotonic() + 8

    def objects(*args: str) -> dict[str, Any]:
        if time.monotonic() >= deadline:
            return {}
        result = kubectl("get", *args, "-o", "json", deadline=deadline)
        return json.loads(result.stdout) if result.returncode == 0 else {}

    uid = objects("namespace", session.namespace).get("metadata", {}).get("uid")
    if not uid or (session.namespace_uid is not None and uid != session.namespace_uid):
        return
    session.namespace_uid = uid
    resources = objects("-n", session.namespace, "deployments,pods,pvc,events")
    evidence: dict[str, Any] = {
        "run_id": session.evidence_id,
        "namespace": session.namespace,
        "namespace_uid": uid,
        "stage": stage,
        "elapsed_seconds": round(time.monotonic() - session.started_at, 2),
        "resources": summarize_resources(resources),
    }
    if stage != "created":
        evidence["log_markers"] = startup_markers(session.namespace, deadline)

    target = session.root / ".cache/session-evidence" / session.namespace / session.evidence_id
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{stage}.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


def summarize_resources(resources: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in resources.get("items", [])[:150]:
        meta = item["metadata"]
        status = item.get("status", {})
        row: dict[str, Any] = {"kind": item["kind"], "name": meta["name"]}
        match item["kind"]:
            case "Deployment":
                row.update(ready=status.get("readyReplicas", 0), desired=item["spec"].get("replicas", 1))
            case "PersistentVolumeClaim":
                row["phase"] = status.get("phase")
            case "Pod":
                row["conditions"] = [
                    {key: condition.get(key) for key in ("type", "status", "reason")}
                    for condition in status.get("conditions", [])
                    if condition["type"] in {"PodScheduled", "Ready"}
                ]
                row["containers"] = [
                    {
                        "name": container["name"],
                        "restarts": container.get("restartCount"),
                        "waiting": container.get("state", {}).get("waiting", {}).get("reason"),
                        "exit": (
                            container.get("state", {}).get("terminated")
                            or container.get("lastState", {}).get("terminated", {})
                        ).get("exitCode"),
                    }
                    for container in status.get("initContainerStatuses", []) + status.get("containerStatuses", [])
                ]
            case "Event":
                if item.get("reason") not in {"FailedScheduling", "Scheduled", "FailedMount", "BackOff"}:
                    continue
                row.update(reason=item["reason"], object=item.get("involvedObject", {}).get("name"))
        rows.append(row)

    return rows


def startup_markers(namespace: str, deadline: float) -> dict[str, list[str]]:
    from tests.integration.lifecycle import kubectl

    excerpts = {}
    for deployment, flags, markers in (
        ("cvat-backend-server", ("-c", "cvat-backend"), ("waiting for Redis migrations",)),
        ("cvat-opa", (), ("connection refused", "bundle download failed")),
    ):
        if time.monotonic() >= deadline:
            break
        result = kubectl(
            "-n",
            namespace,
            "logs",
            f"deployment/{deployment}",
            *flags,
            "--tail=15",
            "--limit-bytes=4096",
            deadline=deadline,
        )
        if result.returncode == 0:
            excerpts[deployment] = [marker for marker in markers if marker.lower() in result.stdout.lower()]
    return excerpts
