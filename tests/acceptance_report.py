"""Collect live pytest outcomes for a supervised acceptance run."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from scripts.acceptance import RUN_DIR, write_json

if TYPE_CHECKING:
    from collections.abc import Generator

    from tests.integration.lifecycle import Session

REQUIRED = (
    "tests/integration/test_managed_dataset.py::test_live_mixed_sources_publish_exact_payload_and_reuse_completed_tasks",
    "tests/integration/test_managed_dataset.py::test_live_packaged_dataset_fetch[normal]",
    "tests/integration/test_managed_dataset.py::test_live_packaged_dataset_fetch[ignored-tasks]",
    "tests/integration/test_managed_dataset.py::test_live_packaged_dataset_fetch[invalid-source]",
    "tests/integration/test_live_from_cvat.py",
    "tests/integration/test_live_shared_cache.py",
)
_reports: dict[str, dict[str, str]] = {}


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(
    fixturedef: pytest.FixtureDef[Session],
) -> Generator[None, Session, Session]:
    result = yield
    if fixturedef.argname == "live_run":
        write_json(Path(os.environ[RUN_DIR]) / "namespace.json", {"namespace": result.namespace})
    return result


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if not report.nodeid.startswith("tests/integration/"):
        return
    nodeid = report.nodeid.split("@live", 1)[0]
    outcome: str = report.outcome
    if getattr(report, "wasxfail", None) is not None:
        outcome = "xfail" if report.skipped else "xpass"
    _reports.setdefault(nodeid, {})[report.when] = outcome


def pytest_sessionfinish(session: pytest.Session) -> None:
    if hasattr(session.config, "workerinput"):
        return
    required_passed = all(
        any(node == target or node.startswith((f"{target}::", f"{target}[")) for node in _reports)
        for target in REQUIRED
    )
    for node, phases in _reports.items():
        if any(node == target or node.startswith((f"{target}::", f"{target}[")) for target in REQUIRED):
            required_passed &= all(phases.get(phase) == "passed" for phase in ("setup", "call", "teardown"))
    run = Path(os.environ[RUN_DIR])
    write_json(run / "cases.json", {"live_cases": _reports, "required_cases_passed": required_passed})
