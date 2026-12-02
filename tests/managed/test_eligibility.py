"""Managed partitions use the observed regular jobs even when task-level flags disagree."""

from contextlib import nullcontext
from pathlib import Path

import pandas as pd
import pytest

from cveta2.domain.managed.snapshot import ObservedTask
from tests.managed.test_init import Sources, box, initialize, regular_job


@pytest.mark.parametrize("special_type", ["ground_truth", "consensus_replica", None])
@pytest.mark.parametrize("regular_complete", [True, False])
def test_regular_jobs_decide_partition_and_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, special_type: str | None, *, regular_complete: bool
) -> None:
    sources = Sources()
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(sources))
    regular = regular_job(20)
    jobs = [regular] if regular_complete else []
    if special_type:
        jobs.append(regular.model_copy(update={"job_id": 990, "type": special_type, "state": "new"}))
    sources.jobs[20] = jobs
    for row in sources.tasks[20]:
        row["task_completed"] = not regular_complete
    initial = initialize(tmp_path / "initial")
    sources.tasks[30] = [box("unrelated.jpg", "added", 30)]
    sources.reads.clear()
    updated = initial.update(output=tmp_path / "updated")
    assert sources.reads == [30]
    for dataset in (initial, updated):
        rows = pd.read_csv(dataset.directory / "dataset.csv")
        assert list(rows.loc[rows.image_name == "steel.jpg", "instance_label"]) == (
            ["new", "new2"] if regular_complete else ["old"]
        )
        progress = pd.read_csv(dataset.directory / "extended/in_progress.csv.tar.gz")
        assert list(progress.instance_label) == (["wait"] if regular_complete else ["new", "new2", "wait"])


def test_task_minimum_orders_stage_before_state_and_excludes_special_jobs() -> None:
    base = regular_job(20)
    complete = base.model_copy(update={"job_id": 201})
    in_progress = base.model_copy(update={"job_id": 202, "state": "in progress"})
    waiting = base.model_copy(update={"job_id": 203, "state": "rejected"})
    earlier = base.model_copy(update={"job_id": 204, "stage": "validation"})
    special = base.model_copy(update={"job_id": 205, "type": "ground_truth", "stage": "annotation"})
    for jobs, minimum in [
        ([complete, special], ("acceptance", "completed")),
        ([complete, in_progress], ("acceptance", "in progress")),
        ([in_progress, waiting], ("acceptance", "rejected")),
        ([waiting, earlier], ("validation", "completed")),
        ([special], None),
    ]:
        task = ObservedTask(task_id=20, status="completed", outcome="read", updated_at=base.updated_at, jobs=jobs)
        assert task.minimum_status == minimum
