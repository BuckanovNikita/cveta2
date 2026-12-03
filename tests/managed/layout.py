"""Hand-written fixtures for the generated files of a managed test directory.

A fixture edits the fetch snapshot as one mapping whose CVAT project sources hold
their tasks inline. These helpers split that mapping into ``snapshot.yaml`` and
``tasks.csv`` and join the two files back, independently of the product codec.
"""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

ROOT_FILES = ("dataset.yaml", "snapshot.yaml", "tasks.csv", "classes.yaml", "dataset.csv")
TASK_COLUMNS = (
    "source_index",
    "task_id",
    "task_status",
    "task_updated_at",
    "outcome",
    "job_id",
    "job_type",
    "start_frame",
    "stop_frame",
    "job_stage",
    "job_state",
    "job_updated_at",
)
_JOB_KEYS = ("job_id", "type", "start_frame", "stop_frame", "stage", "state", "updated_at")


def _text(value: object) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def tasks_csv(sources: Iterable[Mapping[str, Any]]) -> str:
    """Render the inline tasks of each source as the text of ``tasks.csv``."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(TASK_COLUMNS)
    for index, source in enumerate(sources):
        for task in source.get("tasks", []):
            head = [index, task["task_id"], task["status"], _text(task["updated_at"]), task["outcome"]]
            for job in task["jobs"] or [dict.fromkeys(_JOB_KEYS, "")]:
                writer.writerow([*head, *(_text(job[key]) for key in _JOB_KEYS)])
    return stream.getvalue()


def save_fetch(directory: Path, snapshot: Mapping[str, Any]) -> None:
    """Write ``snapshot.yaml`` and ``tasks.csv`` from a snapshot mapping with inline tasks."""
    sources = [{key: value for key, value in source.items() if key != "tasks"} for source in snapshot["sources"]]
    metadata = {**snapshot, "sources": sources}
    (directory / "snapshot.yaml").write_text(yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8")
    (directory / "tasks.csv").write_text(tasks_csv(snapshot["sources"]), encoding="utf-8")


def load_fetch(directory: Path) -> dict[str, Any]:
    """Read ``snapshot.yaml`` and ``tasks.csv`` back as one mapping with inline tasks."""
    snapshot: dict[str, Any] = yaml.safe_load((directory / "snapshot.yaml").read_text(encoding="utf-8"))
    tasks: dict[tuple[int, int], dict[str, Any]] = {}
    with (directory / "tasks.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            key = int(row["source_index"]), int(row["task_id"])
            task = tasks.setdefault(
                key,
                {
                    "task_id": key[1],
                    "status": row["task_status"],
                    "updated_at": row["task_updated_at"],
                    "outcome": row["outcome"],
                    "jobs": [],
                },
            )
            if row["job_id"]:
                task["jobs"].append(
                    {
                        "job_id": int(row["job_id"]),
                        "type": row["job_type"],
                        "start_frame": int(row["start_frame"]),
                        "stop_frame": int(row["stop_frame"]),
                        "stage": row["job_stage"],
                        "state": row["job_state"],
                        "updated_at": row["job_updated_at"],
                    }
                )
    for index, source in enumerate(snapshot["sources"]):
        if source["type"] == "cvat-project":
            source["tasks"] = [task for (owner, _), task in sorted(tasks.items()) if owner == index]
    return snapshot


def save_classes(directory: Path, records: Iterable[Mapping[str, Any]] = (), *, empty: Iterable[int] = ()) -> None:
    """Write ``classes.yaml``, expecting a box of every API record except the ``empty`` numbers."""
    excluded = set(empty)
    classes = [
        {"api": dict(record), "retired": False, "old_names": [], "is_empty": record["number"] in excluded}
        for record in records
    ]
    (directory / "classes.yaml").write_text(
        yaml.safe_dump({"classes": classes}, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )


def load_classes(directory: Path) -> list[dict[str, Any]]:
    """Read the entries of ``classes.yaml``."""
    entries: list[dict[str, Any]] = yaml.safe_load((directory / "classes.yaml").read_text(encoding="utf-8"))["classes"]
    return entries


def expect_only_used_classes(directory: Path) -> None:
    """Review ``classes.yaml`` as a reviewer would: expect each class ``dataset.csv`` labels and no other."""
    with (directory / "dataset.csv").open(encoding="utf-8", newline="") as stream:
        labels = {row["instance_label"] for row in csv.DictReader(stream) if row.get("instance_label")}
    entries = load_classes(directory)
    for entry in entries:
        entry["is_empty"] = entry["api"]["name"] not in labels
    save_entries(directory, entries)


def save_entries(directory: Path, entries: Iterable[Mapping[str, Any]]) -> None:
    """Write edited ``classes.yaml`` entries back as a reviewer saves the file."""
    (directory / "classes.yaml").write_text(
        yaml.safe_dump({"classes": list(entries)}, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
