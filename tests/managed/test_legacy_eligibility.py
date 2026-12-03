"""Update from generations without source archives and from completed tasks recorded without regular jobs."""

from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from tests.managed.layout import load_fetch, save_fetch
from tests.managed.test_init import Sources, box, initialize, regular_job


def _remove_source_archives(directory: Path, snapshot: dict[str, Any]) -> None:
    for name in list(snapshot["extended"]["archives"]):
        if name.startswith("extended/sources/"):
            (directory / name).unlink()
            snapshot["extended"]["archives"].remove(name)


@pytest.mark.parametrize(("source_archives", "raw"), [(True, False), (False, True), (False, False)])
def test_completed_task_without_jobs_loses_its_only_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, source_archives: bool, raw: bool
) -> None:
    reader = Sources()
    reader.tasks[20].append(box("only.jpg", "old winner", 20))
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    parent = initialize(tmp_path / "parent", raw=raw)
    snapshot = load_fetch(parent.directory)
    for task in snapshot["sources"][1]["tasks"]:
        if task["task_id"] == 20:
            task["jobs"] = []
    if not source_archives:
        _remove_source_archives(parent.directory, snapshot)
    save_fetch(parent.directory, snapshot)
    reader.jobs[20] = []
    reader.reads.clear()
    child = parent.update(output=tmp_path / "updated", raw=raw)

    rows = pd.read_csv(child.directory / "dataset.csv").set_index("image_name")
    assert "only.jpg" not in rows.index
    assert rows.loc["steel.jpg", "instance_label"] == "old"
    progress = pd.read_csv(child.directory / "extended/in_progress.csv.tar.gz")
    assert "only.jpg" in set(progress.image_name)
    assert reader.reads.count(20) == (0 if source_archives or raw else 1)


def test_metadata_only_update_preserves_review_without_source_archives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = Sources()
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    parent = initialize(tmp_path / "parent")
    snapshot = load_fetch(parent.directory)
    _remove_source_archives(parent.directory, snapshot)
    task = next(task for task in snapshot["sources"][1]["tasks"] if task["task_id"] == 12)
    task["updated_at"] = "2024-01-01T00:00:00Z"
    save_fetch(parent.directory, snapshot)
    path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(path)
    reviewed.loc[reviewed.image_name != "steel.jpg"].to_csv(path, index=False)
    reader.reads.clear()

    child = parent.update(output=tmp_path / "next")

    assert reader.reads == []
    assert pd.read_csv(child.directory / "dataset.csv").image_name.tolist() == ["other.jpg"]
    updated = load_fetch(child.directory)
    task = next(task for task in updated["sources"][1]["tasks"] if task["task_id"] == 12)
    assert task["updated_at"] != "2024-01-01T00:00:00Z"


def test_reopening_winner_with_only_partition_archives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reader = Sources()
    reader.tasks[20].append(box("only.jpg", "old winner", 20))
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    parent = initialize(tmp_path / "parent")
    snapshot = load_fetch(parent.directory)
    _remove_source_archives(parent.directory, snapshot)
    save_fetch(parent.directory, snapshot)
    reader.jobs[20] = [regular_job(20).model_copy(update={"state": "new"})]

    child = parent.update(output=tmp_path / "reopened")

    assert "only.jpg" not in set(pd.read_csv(child.directory / "dataset.csv").image_name)
    pending = pd.read_csv(child.directory / "extended/in_progress.csv.tar.gz")
    assert "only.jpg" in set(pending.image_name)
