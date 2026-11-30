"""Shared admission state. ConfigMap replacement fences competing writers."""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar, cast

from tests.integration import lifecycle as lc

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager

Document = dict[str, Any]
Runs = dict[str, Document]
T = TypeVar("T")


COORDINATOR = os.getenv("CVETA2_STAND_COORDINATOR", "cveta2-coordination")
REGISTRY = "stand-registry"
LEASE = "stand-admission"
LEASE_SECONDS = 60
RUN_VARIABLE = "CVETA2_STAND_RUN_ID"
LABEL = "cveta2-integration/run"
OWNER = "cveta2-integration/owner"
EXPIRY = "cveta2-integration/expires"
SCOPE = "cveta2-integration/coordinator"
RETAIN = "cveta2-integration/retain"
KEEP_STATE = "cveta2-integration/keep-state"
ACTIVE = {"reserved", "provisioning", "ready", "failed_retained"}
TERMINAL = {"cancelled", "expired", "failed", "released"}
INTERVAL = 20
TTL = 180
QUEUE_TTL = 600
TERMINAL_LIMIT = 256
HISTORY_SECONDS = 24 * 60 * 60


def owner(root: Path) -> str:
    identity = f"{Path('/etc/machine-id').read_text().strip()}:{root.resolve()}"
    return hashlib.sha256(identity.encode()).hexdigest()[:32]


def snapshot(deadline: float | None = None) -> tuple[Document, Runs, int]:
    result = lc.kubectl("-n", COORDINATOR, "get", "configmap", REGISTRY, "-o", "json", deadline=deadline)
    doc = lc._probe_json(result, "reading stand coordinator")
    data = doc["data"]
    return doc, json.loads(data["runs"]), int(data["limit"])


def issued_ms(run_id: str) -> int:
    if len(run_id) != 32 or any(char not in "0123456789abcdef" for char in run_id):
        return 0
    return int(run_id[:12], 16)


def prune(runs: Runs, retired_through: int, now: float) -> int:
    terminal = [run for run in runs.values() if run["state"] in TERMINAL]
    for run in terminal:
        run.setdefault("finished_at", now)
    terminal.sort(key=lambda run: (run["finished_at"], run["arrival"], run["run_id"]), reverse=True)
    for position, run in enumerate(terminal):
        if position >= TERMINAL_LIMIT or now - run["finished_at"] >= HISTORY_SECONDS:
            run_id = run["run_id"]
            issued = issued_ms(run_id)
            if issued <= int((now + 60) * 1000):
                retired_through = max(retired_through, issued)
            del runs[run_id]
    return retired_through


def change[T](
    update: Callable[[Runs, int], T],
    *,
    before_write: Callable[[], None] | None = None,
    submitted_id: str | None = None,
) -> T:
    for _ in range(12):
        doc, runs, limit = snapshot(time.monotonic() + 10)
        data = doc["data"]
        before = json.dumps(runs, sort_keys=True)
        retired = int(data.get("retired-through-ms", "0"))
        now = time.time()
        if submitted_id is not None and submitted_id not in runs:
            issued = issued_ms(submitted_id)
            if not max(retired, int((now - HISTORY_SECONDS) * 1000)) < issued <= int((now + 60) * 1000):
                lc.fail("run ID is expired, retired or invalid; mint a fresh ID with lifecycle new-run-id")
        value = update(runs, limit)
        cutoff = prune(runs, retired, now)
        after = json.dumps(runs, sort_keys=True)
        if before == after and cutoff == retired:
            return value
        if before_write is not None:
            before_write()
        data.update(runs=after, **{"retired-through-ms": str(cutoff)})
        result = lc.kubectl("-n", COORDINATOR, "--request-timeout=5s", "replace", "-f", "-", stdin=json.dumps(doc))
        if result.returncode == 0:
            return value
        if "(Conflict)" not in result.stderr:
            lc.fail("could not update stand coordinator", result.stderr.strip())
    raise lc.LifecycleError("stand coordinator remained busy; retry")


def read_lease() -> Document:
    return lc._probe_json(
        lc.kubectl("-n", COORDINATOR, "get", "lease", LEASE, "-o", "json", deadline=time.monotonic() + 5),
        "reading admission Lease",
    )


def replace_lease(lease: Document) -> bool:
    result = lc.kubectl("-n", COORDINATOR, "--request-timeout=5s", "replace", "-f", "-", stdin=json.dumps(lease))
    if result.returncode != 0 and "(Conflict)" not in result.stderr:
        lc.fail("updating admission Lease failed", result.stderr.strip())
    return result.returncode == 0


@contextmanager
def admission_lease() -> Iterator[Callable[[], None] | None]:
    lease = read_lease()
    spec = lease.setdefault("spec", {})
    now = datetime.now(UTC)
    if spec.get("holderIdentity"):
        renewed = datetime.fromisoformat(spec["renewTime"])
        if (now - renewed).total_seconds() < spec["leaseDurationSeconds"]:
            yield None
            return
    holder = secrets.token_hex(16)
    spec.update(holderIdentity=holder, leaseDurationSeconds=LEASE_SECONDS, renewTime=now.isoformat())
    if not replace_lease(lease):
        yield None
        return

    def fence() -> None:
        current = read_lease()
        if (
            current["spec"].get("holderIdentity") != holder
            or (datetime.now(UTC) - now).total_seconds() >= LEASE_SECONDS
        ):
            raise lc.InfrastructureUnavailableError("admission Lease expired before the reservation could be written")

    try:
        yield fence
    finally:
        try:
            current = read_lease()
            if current["spec"].get("holderIdentity") == holder:
                current["spec"].pop("holderIdentity")
                replace_lease(current)
        except lc.LifecycleError as error:
            lc.warn(f"admission Lease will expire: {error}")


def inventory(deadline: float | None = None) -> list[Document]:
    result = lc.kubectl("get", "namespaces", "-l", "=".join(lc.PART_OF), "-o", "json", deadline=deadline)
    return [item["metadata"] for item in lc._probe_json(result, "listing integration namespaces")["items"]]


def queue(runs: Runs) -> list[Document]:
    return sorted((r for r in runs.values() if r["state"] == "queued"), key=lambda r: (r["arrival"], r["run_id"]))


def owned(run: Document | None, root: Path) -> None:
    if not run or run.get("owner") != owner(root):
        lc.fail("the run is owned by a different checkout, or its identity is unknown")


def submit(root: Path, run_id: str, timeout: float | None, *, default: bool = False) -> str:
    lc.require_session_name("cveta2-it-" + run_id)
    now = time.time()
    sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()  # noqa: S603, S607

    def update(runs: Runs, _limit: int) -> str:
        reconcile(runs, inventory(time.monotonic() + 10))
        if default:
            for entry in runs.values():
                if entry["owner"] == owner(root) and entry["default"] and entry["state"] not in TERMINAL:
                    return str(entry["run_id"])
        if run_id in runs:
            owned(runs[run_id], root)
            if runs[run_id]["git_sha"] != sha:
                lc.fail("run belongs to a different commit")
            return run_id
        runs[run_id] = {
            "run_id": run_id,
            "owner": owner(root),
            "git_sha": sha,
            "default": default,
            "state": "queued",
            "arrival": now,
            "queue_expires": now + QUEUE_TTL,
            "deadline": now + timeout if timeout is not None else None,
            "namespace": None,
            "health": "pending",
        }
        return run_id

    return change(update, submitted_id=run_id)


def reconcile(runs: Runs, namespaces: list[Document]) -> None:
    now = time.time()
    live = {
        meta.get("labels", {}).get(LABEL): meta
        for meta in namespaces
        if meta.get("annotations", {}).get(SCOPE) == COORDINATOR and meta.get("labels", {}).get(OWNER)
    }
    for run in runs.values():
        run_id = run["run_id"]
        if run["state"] == "queued":
            deadline = min(
                run["deadline"] if run["deadline"] is not None else math.inf,
                run.get("queue_expires", run["arrival"] + QUEUE_TTL),
            )
            if now >= deadline:
                run["state"] = "expired"
        meta = live.get(run_id)
        matches = meta is not None and (
            (run.get("namespace_uid") or run.get("token")) is not None
            and (not run.get("namespace_uid") or run["namespace_uid"] == meta["uid"])
            and (not run.get("token") or run["token"] == meta["labels"].get(lc.SESSION_TOKEN_LABEL))
        )
        if run["state"] in ACTIVE and matches and meta is not None:
            namespace_owner = meta["labels"][OWNER]
            if run["owner"] != namespace_owner:
                run["default"] = False
            run.update(namespace=meta["name"], namespace_uid=meta["uid"], owner=namespace_owner)
            annotations = meta.get("annotations", {})
            run["retention"] = annotations.get(RETAIN)
            if meta.get("deletionTimestamp"):
                run["health"] = "terminating"
            elif run["retention"] == "kept" and annotations.get(KEEP_STATE) in {"ready", "failed_retained"}:
                state = annotations[KEEP_STATE]
                run.update(state=state, health="ready" if state == "ready" else "failed")
        if run["state"] in ACTIVE and not matches and (run["namespace"] or now >= run["expires"]):
            run["state"] = "released" if run["namespace"] else "expired"


def availability(root: Path, runs: Runs, limit: int, deadline: float, run_id: str | None = None) -> str | None:
    active = [r for r in runs.values() if r["state"] in ACTIVE]
    if any(r["run_id"] == run_id for r in active):
        return None
    waiting = queue(runs)
    if len(active) >= limit:
        holders = ", ".join(r["run_id"] for r in active)
        return f"session_limit ({len(active)}/{limit}); holders: {holders or 'none'}"
    if waiting and waiting[0]["run_id"] != run_id:
        return f"earlier waiter: {waiting[0]['run_id']}"
    return lc.node_admission(root, deadline, claims=active)


def try_admit(root: Path, run_id: str, runs: Runs, limit: int) -> tuple[str, str | None]:
    namespaces = inventory(time.monotonic() + 10)
    reconcile(runs, namespaces)
    run = runs[run_id]
    owned(run, root)
    if run["state"] != "queued":
        return str(run["state"]), None
    reason = availability(root, runs, limit, time.monotonic() + 15, run_id)
    if run["deadline"] is not None and time.time() >= run["deadline"]:
        run["state"] = "expired"
    elif reason is None:
        quota = lc.quota_requests(root, time.monotonic() + 10)
        run.update(state="reserved", expires=time.time() + TTL, quota=quota)
    return str(run["state"]), reason


def queue_heartbeat(root: Path, run_id: str) -> AbstractContextManager[None]:
    return _heartbeat(root, run_id, state="queued")


def reservation_heartbeat(root: Path, run_id: str) -> AbstractContextManager[None]:
    return _heartbeat(root, run_id, state="reserved")


@contextmanager
def _heartbeat(root: Path, run_id: str, *, state: str) -> Iterator[None]:
    stopped = threading.Event()

    def renew(runs: Runs, _limit: int) -> bool:
        run = runs.get(run_id)
        owned(run, root)
        assert run is not None
        if run["state"] != state:
            return False
        reconcile({run_id: run}, [])
        if run["state"] != state:
            return False
        if state == "reserved":
            run["expires"] = time.time() + TTL
        else:
            run["queue_expires"] = time.time() + QUEUE_TTL
        return True

    def heartbeat() -> None:
        while not stopped.wait(INTERVAL):
            try:
                if not change(renew):
                    return
            except lc.LifecycleError as error:
                lc.warn(f"{run_id}: {state} renewal failed: {error}")

    if state == "reserved" and not change(renew):
        lc.fail(f"{run_id}: reservation unavailable before starting tests")
    threading.Thread(target=heartbeat, daemon=True).start()
    try:
        yield
    finally:
        stopped.set()


def admit(root: Path, run_id: str, notify: Callable[[str], None]) -> None:
    _, runs, _ = snapshot(time.monotonic() + 10)
    run = runs.get(run_id)
    owned(run, root)
    assert run is not None
    if run["state"] == "reserved" and time.time() < run["expires"]:
        return
    deadline = run["deadline"] if run["deadline"] is not None else math.inf
    previous = None
    with queue_heartbeat(root, run_id):
        while time.time() < deadline:
            try:
                with admission_lease() as fence:
                    if fence is not None:
                        state, reason = change(
                            lambda runs, limit: try_admit(root, run_id, runs, limit), before_write=fence
                        )
                    else:
                        state, reason = "queued", "admission Lease is held"
            except lc.InfrastructureUnavailableError as error:
                state, reason = "queued", str(error)
            if state == "reserved":
                return
            if state != "queued":
                raise lc.InfrastructureUnavailableError(f"{run_id}: {state}")
            if reason != previous:
                notify(f"{run_id}: queued ({reason})")
                previous = reason
            time.sleep(min(lc.POLL_SECONDS, max(0, deadline - time.time())))
    raise lc.InfrastructureUnavailableError(f"{run_id}: admission deadline expired")


def transition(root: Path, run_id: str, expected: set[str], **fields: Any) -> Document:
    def update(runs: Runs, _limit: int) -> Document:
        run = runs.get(run_id)
        owned(run, root)
        assert run is not None
        if run["state"] not in expected:
            lc.fail(f"{run_id}: expected {', '.join(expected)}, found {run['state']}")
        if run["state"] in ACTIVE and run["namespace"]:
            meta = metadata(run["namespace"], deadline=time.monotonic() + 10)
            if meta is None or meta["uid"] != run["namespace_uid"] or meta.get("deletionTimestamp"):
                lc.fail(f"{run_id}: recorded namespace is gone, terminating or replaced")
            verify(root, meta, run.get("token"))
        elif run["state"] in {"reserved", "provisioning"} and time.time() >= run["expires"]:
            lc.fail(f"{run_id}: reservation expired")
        run.update(fields)
        return run.copy()

    return change(update)


def metadata(namespace: str, *, deadline: float | None = None) -> Document | None:
    result = lc.kubectl("get", "namespace", namespace, "--ignore-not-found", "-o", "json", deadline=deadline)
    if result.returncode == 0 and not result.stdout.strip():
        return None
    return cast("Document", lc._json_output(result, f"reading namespace {namespace}")["metadata"])


def verify(root: Path, meta: Document, token: str | None = None) -> None:
    labels = meta.get("labels", {})
    if labels.get(lc.PART_OF[0]) != lc.PART_OF[1] or not labels.get(LABEL):
        lc.fail(f"{meta['name']}: ownership is unknown; reconcile the legacy namespace explicitly")
    if meta.get("annotations", {}).get(SCOPE) != COORDINATOR:
        lc.fail(f"{meta['name']}: foreign coordinator")
    if labels.get(OWNER) != owner(root) or (token is not None and labels.get(lc.SESSION_TOKEN_LABEL) != token):
        lc.fail(f"{meta['name']}: foreign namespace identity")


def retain(root: Path, namespace: str, token: str, uid: str, *, ready: bool) -> None:
    """Publish explicit retention against the namespace observed by this owner."""
    for _ in range(3):
        meta = metadata(namespace)
        if meta is None or meta["uid"] != uid or meta.get("deletionTimestamp"):
            lc.fail(f"{namespace}: namespace changed before retention could be recorded")
        verify(root, meta, token)
        state = "ready" if ready else "failed_retained"
        patch = {
            "metadata": {
                "resourceVersion": meta["resourceVersion"],
                "annotations": {RETAIN: "kept", KEEP_STATE: state},
            }
        }
        result = lc.kubectl("patch", "namespace", namespace, "--type=merge", "-p", json.dumps(patch))
        if result.returncode == 0:
            return
        if "(Conflict)" not in result.stderr:
            lc.fail(f"{namespace}: could not record explicit retention")
    lc.fail(f"{namespace}: namespace remained busy while recording retention")


def delete(meta: Document) -> bool:
    preconditions = {key: meta[key] for key in ("uid", "resourceVersion")}
    return (
        lc.kubectl(
            "delete",
            "--raw",
            "/api/v1/namespaces/" + meta["name"],
            "-f",
            "-",
            stdin=json.dumps({"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": preconditions}),
        ).returncode
        == 0
    )


def sweep(*, apply: bool) -> None:
    for meta in inventory():
        labels = meta.get("labels", {})
        annotations = meta.get("annotations", {})
        if not all(labels.get(key) for key in (LABEL, OWNER, lc.SESSION_TOKEN_LABEL)):
            lc.log(f"{meta['name']}: legacy, ownership unknown")
            continue
        if annotations.get(SCOPE) != COORDINATOR:
            continue
        try:
            expiry = float(annotations[EXPIRY])
        except (KeyError, ValueError):
            lc.warn(f"{meta['name']}: missing or invalid expiry")
            continue
        if annotations.get(RETAIN) != "automatic" or not math.isfinite(expiry) or expiry > time.time():
            continue
        lc.log(f"{meta['name']} {meta['uid']}: {'delete' if apply else 'would delete'}")
        if apply and not meta.get("deletionTimestamp") and not delete(meta):
            lc.warn(f"{meta['name']}: deletion did not commit; reconcile on the next sweep")
    if apply:
        change(lambda runs, _limit: reconcile(runs, inventory()))


def release(root: Path, namespace: str) -> None:
    def update(runs: Runs, _limit: int) -> None:
        for run in runs.values():
            if run["namespace"] == namespace and run["state"] in ACTIVE:
                owned(run, root)
                run.update(state="released", health="gone")

    change(update)


def handoff(root: Path, namespace: str, destination: Path) -> None:
    meta = metadata(namespace)
    if meta is None:
        lc.fail(f"{namespace}: missing namespace")
    verify(root, meta)
    if meta.get("annotations", {}).get(RETAIN) != "kept" or meta.get("deletionTimestamp"):
        lc.fail("only an idle kept session may be handed off")
    run_id = meta["labels"][LABEL]
    _, runs, _ = snapshot(time.monotonic() + 10)
    run = runs.get(run_id)
    owned(run, root)
    if not run or run["state"] != "ready":
        lc.fail("only a ready kept session may be handed off")
    new_owner = owner(destination)
    patch = {"metadata": {"resourceVersion": meta["resourceVersion"], "labels": {OWNER: new_owner}}}
    lc.kubectl_ok("patch", "namespace", namespace, "--type=merge", "-p", json.dumps(patch), what="handing off session")
    change(lambda entries, _limit: reconcile(entries, inventory()))
