"""Run clean-tip acceptance in a user-systemd service."""
# Local commands use argv without a shell and inherit the operator PATH.
# ruff: noqa: S603, S607

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from time import sleep

RUN_DIR = "CVETA2_ACCEPTANCE_RUN_DIR"
RUN_ID = "CVETA2_ACCEPTANCE_RUN_ID"


def new_run_id() -> str:
    """Generate a timestamped run ID that can be fenced after pruning."""
    return f"{time.time_ns() // 1_000_000:012x}{uuid.uuid4().hex[:20]}"


def now() -> str:
    return datetime.now(UTC).isoformat()


def write_json(path: Path, data: dict[str, object]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_json(path: Path) -> dict[str, object]:
    with path.open(encoding="utf-8") as stream:
        data: dict[str, object] = json.load(stream)
    return data


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).rstrip("\n")


def run_root() -> Path:
    default = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "cveta2"
    return Path(os.environ.get("CVETA2_STAND_STATE_DIR") or default).expanduser().resolve() / "acceptance"


def unit(run: Path) -> str:
    return f"cveta2-acceptance-{run.name}.service"


def clean(checkout: Path, sha: object) -> None:
    if git("rev-parse", "HEAD", cwd=checkout) != sha:
        raise RuntimeError("Acceptance checkout moved away from its submitted SHA")
    if git("status", "--porcelain", "--untracked-files=all", cwd=checkout):
        raise RuntimeError("Acceptance checkout is dirty")


def cleanup(run: Path, *, namespace_pending: bool) -> str:
    checkout = run / "checkout"
    try:
        for name in (".cache/session-results", ".cache/session-evidence", ".coverage"):
            source = checkout / name
            destination = run / source.name
            if source.is_dir():
                shutil.copytree(source, destination, dirs_exist_ok=True)
            elif source.is_file():
                shutil.copy2(source, destination)
        artifacts = run.parent.parent / "session-artifacts"
        for path in (run / "session-results").rglob("*.json"):
            artifact = read_json(path).get("artifact")
            if (
                isinstance(artifact, str)
                and re.fullmatch(r"[0-9a-f]{64}", artifact)
                and not (artifacts / artifact).is_dir()
            ):
                print(f"Runner artifact {artifact} has not been published. Retaining checkout.", file=sys.stderr)
                return "incomplete"
        if namespace_pending:
            return "incomplete"
        if checkout.exists():
            shutil.rmtree(checkout)
    except (OSError, ValueError) as error:
        print(f"Checkout cleanup incomplete: {error}", file=sys.stderr)
        return "incomplete"
    return "complete"


def read_evidence(run: Path) -> dict[str, object]:
    evidence: dict[str, object] = {}
    for name in ("namespace", "cases", "test-exit", "setup-exit", "teardown"):
        path = run / f"{name}.json"
        if path.exists():
            evidence.update(read_json(path))
    logfile = run / "run.log"
    if (
        "teardown" not in evidence
        and "namespace_uid" not in evidence
        and logfile.exists()
        and evidence.get("namespace")
    ):
        marker = f"==> live session {evidence['namespace']}: "
        with logfile.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if marker in line:
                    evidence["teardown"] = "complete" if line.rstrip().endswith(f"{marker}deleted") else "incomplete"
    return evidence


def finish(run: Path, outcome: str, exit_status: int | None) -> dict[str, object]:
    receipt = read_json(run / "run.json")
    stage_file = run / "stage.json"
    if stage_file.exists():
        receipt.update(read_json(stage_file))
    receipt.update(read_evidence(run))
    if "test_exit_status" not in receipt:
        receipt["test_exit_status"] = None
    namespace_pending = bool(receipt.get("namespace")) and receipt.get("teardown") != "complete"
    receipt.setdefault("teardown", "incomplete" if namespace_pending else "unverified")
    checkout_cleanup = cleanup(run, namespace_pending=namespace_pending)
    if checkout_cleanup != "complete" and outcome != "interrupted":
        outcome = "incomplete"
    receipt.update(outcome=outcome, exit_status=exit_status, finished_at=now(), checkout_cleanup=checkout_cleanup)
    write_json(run / "result.json", receipt)
    return receipt


def supervise(run: Path) -> int:
    checkout = run / "checkout"
    receipt = read_json(run / "run.json")
    interrupted = False
    child: subprocess.Popen[bytes] | None = None

    def terminate(_number: int, _frame: object) -> None:
        nonlocal interrupted
        interrupted = True
        if child is not None and child.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)

    signal.signal(signal.SIGTERM, terminate)
    write_json(run / "stage.json", {"stage": "starting", "started_at": now()})
    status = None
    outcome = "failed"
    try:
        clean(checkout, receipt["sha"])
        env = os.environ | {RUN_DIR: str(run), RUN_ID: run.name, "CVETA2_STAND_STATE_DIR": str(run.parent.parent)}
        env["UV_PROJECT_ENVIRONMENT"] = str(checkout / ".venv")
        if not interrupted:
            child = subprocess.Popen(
                ["uv", "run", "--locked", "task", "acceptance"], cwd=checkout, env=env, start_new_session=True
            )
            if interrupted:
                terminate(signal.SIGTERM, None)
            status = child.wait()
            if interrupted:
                # The task may exit before a fixture's SIGTERM cleanup.
                # systemd bounds this wait and kills the unit if cleanup stalls.
                with suppress(ProcessLookupError):
                    while True:
                        os.killpg(child.pid, 0)
                        sleep(0.1)
        clean(checkout, receipt["sha"])
        evidence = read_evidence(run)
        if evidence.get("namespace") and evidence.get("teardown") != "complete":
            outcome = "incomplete"
        elif (
            status == 0
            and evidence.get("teardown") == "complete"
            and evidence.get("test_exit_status") == 0
            and evidence.get("required_cases_passed")
        ):
            outcome = "passed"
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
    finally:
        result = finish(run, "interrupted" if interrupted else outcome, status)
    return 0 if result["outcome"] == "passed" else 1


def submit(ref: str) -> str:
    source = Path(git("rev-parse", "--show-toplevel"))
    sha = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    root = run_root()
    if root.is_relative_to(source) or root.is_relative_to(
        Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).parent
    ):
        raise ValueError("CVETA2_STAND_STATE_DIR must be outside the submitting checkout")
    for previous in root.glob("*/run.json"):
        if not (previous.parent / "result.json").exists() and read_json(previous).get("sha") == sha:
            status(previous.parent)
    run = root / new_run_id()
    run.mkdir(mode=0o700, parents=True)
    with (run / "submit.lock").open("a") as lock, (run / "run.log").open("ab") as log:
        fcntl.flock(lock, fcntl.LOCK_EX)
        write_json(
            run / "run.json",
            {
                "run_id": run.name,
                "ref": ref,
                "sha": sha,
                "source": str(source),
                "submitted_at": now(),
                "namespace": None,
                "started_at": None,
                "stage": "submitted",
            },
        )
        try:
            checkout = run / "checkout"
            git("init", "--quiet", str(checkout))
            git("fetch", "--quiet", "--no-tags", str(source), sha, cwd=checkout)
            git("checkout", "--quiet", "--detach", sha, cwd=checkout)
            worker = run / "acceptance.py"
            shutil.copyfile(__file__, worker)
            subprocess.run(
                [
                    "systemd-run",
                    "--user",
                    "--quiet",
                    f"--unit={unit(run)}",
                    "--property=Type=exec",
                    "--property=KillMode=mixed",
                    "--property=TimeoutStopSec=120",
                    f"--property=StandardOutput=append:{run / 'run.log'}",
                    "--property=StandardError=inherit",
                    f"--setenv=PATH={os.environ['PATH']}",
                    *(
                        f"--setenv={key}"
                        for key in os.environ
                        if key.startswith(("CVETA2_", "DOCKER_")) or key in {"KUBECONFIG", "XDG_STATE_HOME"}
                    ),
                    sys.executable,
                    str(worker),
                    "_worker",
                    str(run),
                ],
                stdout=log,
                stderr=log,
                check=True,
            )
        except (OSError, subprocess.CalledProcessError):
            finish(run, "interrupted", None)
            print(f"Submission interrupted. Read acceptance logs for {run.name}.", file=sys.stderr)
            raise
    return run.name


def status(run: Path) -> dict[str, object]:
    with (run / "submit.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = run / "result.json"
        if result.exists():
            return read_json(result)
        process = subprocess.run(
            ["systemctl", "--user", "show", "--property=ActiveState", "--value", unit(run)],
            capture_output=True,
            text=True,
            check=True,
        )
        if process.stdout.strip() in {"inactive", "failed"}:
            if result.exists():
                return read_json(result)
            return finish(run, "interrupted", None)
        receipt = read_json(run / "run.json")
        stage = run / "stage.json"
        if stage.exists():
            receipt.update(read_json(stage))
        namespace = run / "namespace.json"
        if namespace.exists():
            receipt.update(read_json(namespace))
        receipt["outcome"] = "running"
        return receipt


def active_here() -> None:
    source = git("rev-parse", "--show-toplevel")
    for run in run_root().glob("*/run.json"):
        if (run.parent / "result.json").exists():
            continue
        if read_json(run).get("source") != source and str(run.parent / "checkout") != source:
            continue
        info = status(run.parent)
        if info["outcome"] == "running":
            print(f"  supervised acceptance {run.parent.name} ({info['stage']})")


def main() -> int:  # noqa: C901, PLR0911 - dispatches the CLI operations
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=("submit", "status", "logs", "cancel", "stage", "test-exit", "active", "_worker")
    )
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args()
    if args.operation == "_worker":
        return supervise(Path(args.argument))
    if args.operation == "test-exit":
        write_json(Path(os.environ[RUN_DIR]) / "test-exit.json", {"test_exit_status": int(args.argument)})
        return 0
    if args.operation == "stage":
        directory = os.getenv(RUN_DIR)
        if directory:
            stage = Path(directory) / "stage.json"
            data = read_json(stage)
            data.update(stage=args.argument)
            write_json(stage, data)
        return 0
    if args.operation == "active":
        active_here()
        return 0
    if args.operation == "submit":
        print(submit(args.argument or "HEAD"))
        return 0
    if not args.argument or not re.fullmatch(r"[0-9a-f]{32}", args.argument):
        parser.error("a run ID is required")
    run = run_root() / args.argument
    if not (run / "run.json").is_file():
        parser.error("unknown run ID")
    if args.operation == "logs":
        with (run / "run.log").open("rb") as log:
            shutil.copyfileobj(log, sys.stdout.buffer)
        return 0
    result = status(run)
    if args.operation == "cancel" and result["outcome"] == "running":
        subprocess.run(["systemctl", "--user", "stop", unit(run)], check=True)
        result = status(run)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as failure:
        sys.exit(str(failure))
