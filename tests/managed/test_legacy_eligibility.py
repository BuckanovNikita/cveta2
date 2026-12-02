"""Upgrade partitions produced before managed eligibility used regular jobs."""

from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import yaml

from tests.managed.test_init import Sources, box, initialize, regular_job


def _remove_source_archives(directory: Path, snapshot: dict[str, Any]) -> None:
    for name in list(snapshot["extended"]["archives"]):
        if name.startswith("extended/sources/"):
            (directory / name).unlink()
            snapshot["extended"]["archives"].remove(name)


@pytest.mark.parametrize(("source_archives", "raw"), [(True, False), (False, True), (False, False)])
def test_old_completed_task_with_no_jobs_loses_its_only_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, source_archives: bool, raw: bool
) -> None:
    reader = Sources()
    reader.tasks[20].append(box("only.jpg", "old winner", 20))
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    parent = initialize(tmp_path / "legacy", raw=raw)
    path = parent.directory / "tasks.yaml"
    snapshot = yaml.safe_load(path.read_bytes())
    for task in snapshot["sources"][1]["tasks"]:
        if task["task_id"] == 20:
            task["jobs"] = []
    if not source_archives:
        _remove_source_archives(parent.directory, snapshot)
    path.write_text(yaml.safe_dump(snapshot))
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
    parent = initialize(tmp_path / "legacy")
    history = parent.directory / "tasks.yaml"
    snapshot = yaml.safe_load(history.read_bytes())
    _remove_source_archives(parent.directory, snapshot)
    snapshot["sources"][1]["tasks"][1]["updated_at"] = "2024-01-01T00:00:00Z"
    history.write_text(yaml.safe_dump(snapshot))
    path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(path)
    reviewed.loc[reviewed.image_name != "steel.jpg"].to_csv(path, index=False)
    reader.reads.clear()

    child = parent.update(output=tmp_path / "next")

    assert reader.reads == []
    assert pd.read_csv(child.directory / "dataset.csv").image_name.tolist() == ["other.jpg"]
    updated = yaml.safe_load((child.directory / "tasks.yaml").read_bytes())
    assert updated["sources"][1]["tasks"][1]["updated_at"] != "2024-01-01T00:00:00Z"


def test_reopening_legacy_winner_with_only_partition_archives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reader = Sources()
    reader.tasks[20].append(box("only.jpg", "old winner", 20))
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    parent = initialize(tmp_path / "legacy")
    history = parent.directory / "tasks.yaml"
    snapshot = yaml.safe_load(history.read_bytes())
    _remove_source_archives(parent.directory, snapshot)
    history.write_text(yaml.safe_dump(snapshot))
    reader.jobs[20] = [regular_job(20).model_copy(update={"state": "new"})]

    child = parent.update(output=tmp_path / "reopened")

    assert "only.jpg" not in set(pd.read_csv(child.directory / "dataset.csv").image_name)
    pending = pd.read_csv(child.directory / "extended/in_progress.csv.tar.gz")
    assert "only.jpg" in set(pending.image_name)
