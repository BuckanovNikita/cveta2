"""The files of one managed generation, written and reopened through the public lifecycle."""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pytest
import yaml

from cveta2 import ManagedDataset
from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.snapshot import ObservedJob
from tests.managed.layout import ROOT_FILES, load_classes
from tests.managed.test_init import FIRST, SECOND, STAMP, Sources, box, initialize, sources

__all__ = ["sources"]

TASKS_HEADER = (
    "source_index,task_id,task_status,task_updated_at,outcome,"
    "job_id,job_type,start_frame,stop_frame,job_stage,job_state,job_updated_at\n"
)
DONE = f"acceptance,completed,{STAMP}"


def job(job_id: int, *, kind: str = "annotation", stage: str = "acceptance", state: str = "completed") -> ObservedJob:
    return ObservedJob(
        job_id=job_id, type=kind, start_frame=0, stop_frame=10, stage=stage, state=state, updated_at=STAMP
    )


def tasks_text(directory: Path) -> str:
    """Decode the exact bytes, keeping the line terminators the file has."""
    return (directory / "tasks.csv").read_bytes().decode("utf-8")


def registry() -> list[ApiClass]:
    """Answer out of registry order, with one class no fetched box uses and one extension field."""
    return [
        ApiClass.model_validate({"id": 42, "number": 8, "name": "bus", "threshold": 0.25, "techClass": True}),
        ApiClass.model_validate({"id": 93, "number": 7, "name": "new", "threshold": 0.5, "color": "#00ff00"}),
    ]


def test_init_writes_every_registry_number_with_false_expectations(sources: Sources, tmp_path: Path) -> None:
    sources.registry = registry()
    output = tmp_path / "draft"

    initialize(output)

    assert yaml.safe_load((output / "classes.yaml").read_text(encoding="utf-8")) == {
        "classes": [
            {
                "api": {"id": 93, "number": 7, "name": "new", "threshold": 0.5, "color": "#00ff00"},
                "retired": False,
                "old_names": [],
                "is_empty": False,
            },
            {
                "api": {"id": 42, "number": 8, "name": "bus", "threshold": 0.25, "techClass": True},
                "retired": False,
                "old_names": [],
                "is_empty": False,
            },
        ]
    }


def test_init_writes_one_row_per_job_and_a_marker_for_a_task_without_jobs(sources: Sources, tmp_path: Path) -> None:
    sources.jobs[12] = [job(125, kind="ground_truth", stage="annotation", state="new"), job(121)]
    sources.jobs[21] = []
    output = tmp_path / "draft"

    initialize(output)

    assert tasks_text(output) == TASKS_HEADER + (
        f"1,11,completed,{STAMP},ignored,110,annotation,0,10,{DONE}\n"
        f"1,12,completed,{STAMP},read,121,annotation,0,10,{DONE}\n"
        f"1,12,completed,{STAMP},read,125,ground_truth,0,10,annotation,new,{STAMP}\n"
        f"1,20,completed,{STAMP},read,200,annotation,0,10,{DONE}\n"
        f"1,21,annotation,{STAMP},read,,,,,,,\n"
    )
    snapshot = yaml.safe_load((output / "snapshot.yaml").read_text(encoding="utf-8"))
    assert snapshot.pop("observed_at")
    assert snapshot.pop("extended") == {
        "raw": False,
        "save_tasks": False,
        "archives": [
            "extended/obsolete.csv.tar.gz",
            "extended/in_progress.csv.tar.gz",
            "extended/deleted.csv.tar.gz",
            "extended/sources/source_0.csv.tar.gz",
            "extended/sources/source_1.csv.tar.gz",
            "extended/sources/source_2.csv.tar.gz",
        ],
    }
    assert snapshot == {
        "format": "cveta2-managed-snapshot",
        "schema_version": 4,
        "expected_parent": None,
        "sources": [
            {"type": "s3-csv", "uri": FIRST, "etag": "etag"},
            {
                "type": "cvat-project",
                "project_id": 7,
                "host": "https://cvat.example",
                "organization": None,
                "ignored_task_ids": [11],
            },
            {"type": "s3-csv", "uri": SECOND, "etag": "etag"},
        ],
    }
    assert yaml.safe_load((output / "dataset.yaml").read_text(encoding="utf-8"))["schema_version"] == 2
    assert not (output / "tasks.yaml").exists()


def test_update_rereads_a_task_only_when_a_regular_job_changes_state(sources: Sources, tmp_path: Path) -> None:
    sources.jobs[12] = [job(125, kind="ground_truth", stage="annotation", state="new"), job(121)]
    sources.jobs[21] = []
    parent = initialize(tmp_path / "draft")
    sources.reads.clear()

    same = parent.update(output=tmp_path / "same")

    assert sources.reads == []
    assert (same.directory / "tasks.csv").read_bytes() == (parent.directory / "tasks.csv").read_bytes()

    sources.jobs[12] = [job(125, kind="ground_truth"), job(121)]
    special = same.update(output=tmp_path / "special")

    assert sources.reads == []
    assert f"1,12,completed,{STAMP},read,125,ground_truth,0,10,{DONE}\n" in tasks_text(special.directory)

    sources.jobs[12] = [job(125, kind="ground_truth"), job(121, state="rejected")]
    reopened = special.update(output=tmp_path / "reopened")

    assert sources.reads == [12]
    assert tasks_text(reopened.directory) == TASKS_HEADER + (
        f"1,11,completed,{STAMP},ignored,110,annotation,0,10,{DONE}\n"
        f"1,12,completed,{STAMP},read,121,annotation,0,10,acceptance,rejected,{STAMP}\n"
        f"1,12,completed,{STAMP},read,125,ground_truth,0,10,{DONE}\n"
        f"1,20,completed,{STAMP},read,200,annotation,0,10,{DONE}\n"
        f"1,21,annotation,{STAMP},read,,,,,,,\n"
    )


def test_s3_only_generation_reopens_with_a_header_only_inventory(sources: Sources, tmp_path: Path) -> None:
    parent = ManagedDataset.init(
        tmp_path / "draft",
        reference="Quality/Steel/defects",
        api_url="https://registry.example/classes",
        sources=[FIRST],
    )
    assert tasks_text(parent.directory) == TASKS_HEADER
    sources.reads.clear()

    child = parent.update(output=tmp_path / "next")

    assert sources.reads == []
    assert tasks_text(child.directory) == TASKS_HEADER
    assert parent.verify().archive_count == 4


def test_empty_project_differs_from_a_task_without_jobs(sources: Sources, tmp_path: Path) -> None:
    sources.tasks.clear()
    sources.ignored = ()
    parent = ManagedDataset.init(
        tmp_path / "draft",
        reference="Quality/Steel/defects",
        api_url="https://registry.example/classes",
        sources=["cvat:7", FIRST],
    )

    assert tasks_text(parent.directory) == TASKS_HEADER
    observed = yaml.safe_load((parent.directory / "snapshot.yaml").read_text(encoding="utf-8"))["sources"][0]
    assert observed == {
        "type": "cvat-project",
        "project_id": 7,
        "host": "https://cvat.example",
        "organization": None,
        "ignored_task_ids": [],
    }

    sources.tasks[30] = [box("fresh.jpg", "new", 30, complete=False)]
    sources.jobs[30] = []
    child = parent.update(output=tmp_path / "next")

    assert tasks_text(child.directory) == (TASKS_HEADER + f"0,30,completed,{STAMP},read,,,,,,,\n")
    assert "fresh.jpg" in set(pd.read_csv(child.directory / "extended/in_progress.csv.tar.gz").image_name)
    assert child.update(output=tmp_path / "again").directory.is_dir()


TASK = f"1,81,completed,{STAMP},read"


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        ([f"3,81,completed,{STAMP},read,91,annotation,0,10,{DONE}"], "row 2: source_index"),
        ([f"0,81,completed,{STAMP},read,91,annotation,0,10,{DONE}"], "row 2: source_index"),
        ([f"01,81,completed,{STAMP},read,91,annotation,0,10,{DONE}"], "row 2: source_index must be a whole number"),
        (
            [f"{TASK},91,annotation,0,10,{DONE}", f"1,82,completed,{STAMP},read,91,annotation,0,10,{DONE}"],
            "row 3: duplicate job_id",
        ),
        (
            [f"{TASK},91,annotation,0,10,{DONE}", f"1,81,annotation,{STAMP},read,92,annotation,0,10,{DONE}"],
            "row 3: task fields disagree with row 2",
        ),
        ([f"{TASK},91,annotation,0,10,acceptance,,{STAMP}"], "row 2: incomplete job fields"),
        ([f"{TASK},,,,,,,", f"{TASK},91,annotation,0,10,{DONE}"], "row 3: a row without job fields"),
        ([f"{TASK},91,annotation,0,10,{DONE}", f"{TASK},,,,,,,"], "row 3: a row without job fields"),
        ([f"{TASK},,,,,,,", f"{TASK},,,,,,,"], "row 3: a row without job fields"),
        ([f"{TASK},91,annotation,10,0,{DONE}"], "row 2: stop_frame precedes start_frame"),
        ([f"{TASK},91,annotation,0,10,acceptance,completed,yesterday"], "row 2: invalid job fields updated_at"),
        ([f"1,81,completed,{STAMP},lost,91,annotation,0,10,{DONE}"], "row 2: invalid task fields outcome"),
        ([f"{TASK},91,annotation,0,10,{DONE},extra"], "row 2: expected 12 fields"),
        ([f"{TASK},91,annotation,0,10,acceptance,completed"], "row 2: expected 12 fields"),
        ([f"１,81,completed,{STAMP},read,91,annotation,0,10,{DONE}"], "row 2: source_index must be a whole number"),
        ([f"1,+81,completed,{STAMP},read,91,annotation,0,10,{DONE}"], "row 2: task_id must be a whole number"),
        ([f"{TASK},9.0,annotation,0,10,{DONE}"], "row 2: job_id must be a whole number"),
        ([f"{TASK},91,annotation,-1,10,{DONE}"], "row 2: start_frame must be a whole number"),
        ([f"{TASK},91,annotation,0,ten,{DONE}"], "row 2: stop_frame must be a whole number"),
        ([f"{TASK},0,annotation,0,10,acceptance,completed,noon"], "row 2: invalid job fields job_id, updated_at."),
        ([f"1,0,completed,noon,read,91,annotation,0,10,{DONE}"], "row 2: invalid task fields task_id, updated_at."),
        (
            [
                f"{TASK},91,annotation,0,10,{DONE}",
                f"1,82,completed,{STAMP},read,,,,,,,",
                f"1,82,completed,{STAMP},gone,,,,,,,",
            ],
            "row 4: task fields disagree with row 3",
        ),
        ([f"1,11,completed,{STAMP},read,91,annotation,0,10,{DONE}"], "Inconsistent ignored state"),
    ],
)
def test_inconsistent_task_rows_are_refused_by_verify_and_update(
    sources: Sources, tmp_path: Path, rows: list[str], reason: str
) -> None:
    parent = initialize(tmp_path / "draft")
    (parent.directory / "tasks.csv").write_text(TASKS_HEADER + "".join(f"{row}\n" for row in rows), encoding="utf-8")
    sources.reads.clear()

    blockers = parent.verify().blockers

    assert len(blockers) == 1
    assert reason in blockers[0]
    with pytest.raises(ManagedDatasetError, match=reason):
        parent.update(output=tmp_path / "next")
    assert sources.reads == []
    assert not (tmp_path / "next").exists()


@pytest.mark.usefixtures("sources")
def test_task_inventory_requires_its_fixed_header(tmp_path: Path) -> None:
    parent = initialize(tmp_path / "draft")
    path = parent.directory / "tasks.csv"
    path.write_text(path.read_text(encoding="utf-8").replace("job_updated_at", "updated"), encoding="utf-8")

    assert "CSV header" in parent.verify().blockers[0]
    with pytest.raises(ManagedDatasetError, match="CSV header"):
        parent.update(output=tmp_path / "next")
    assert not (tmp_path / "next").exists()


@pytest.mark.parametrize(
    "missing", [*ROOT_FILES, "extended/deleted.csv.tar.gz", "extended/sources/source_1.csv.tar.gz"]
)
def test_incomplete_generation_is_refused_by_verify_and_update(sources: Sources, tmp_path: Path, missing: str) -> None:
    parent = initialize(tmp_path / "draft")
    (parent.directory / missing).unlink()
    sources.reads.clear()

    assert any(missing in blocker for blocker in parent.verify().blockers)
    with pytest.raises(ManagedDatasetError, match=missing.rsplit("/", 1)[-1]):
        parent.update(output=tmp_path / "next")
    assert sources.reads == []
    assert not (tmp_path / "next").exists()


@pytest.mark.usefixtures("sources")
def test_directory_in_the_retired_layout_is_refused(tmp_path: Path) -> None:
    parent = initialize(tmp_path / "draft")
    path = parent.directory / "dataset.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("schema_version: 2", "schema_version: 1"))

    with pytest.raises(ManagedDatasetError, match=r"retired tasks\.yaml layout"):
        ManagedDataset.open(parent.directory)
    assert "retired tasks.yaml layout" in parent.verify().blockers[0]
    with pytest.raises(ManagedDatasetError, match=r"retired tasks\.yaml layout"):
        parent.update(output=tmp_path / "next")


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("is_empty: false", "is_empty: 'false'", "is_empty"),
        ("retired: false", "retired: 0", "retired"),
        ("old_names: []", "old_names: [bus, bus]", "old_names"),
        ("old_names: []", "old_names: ['']", "old_names"),
        ("number: 8", "number: 7", "Duplicate registry number"),
        ("  is_empty: false\n", "", "is_empty"),
        ("retired: false", "retired: false\n  reviewed: true", "reviewed"),
        ("    name: bus\n", "", "name"),
    ],
)
def test_malformed_class_expectations_are_refused_by_verify_and_update(
    sources: Sources, tmp_path: Path, old: str, new: str, reason: str
) -> None:
    sources.registry = registry()
    parent = initialize(tmp_path / "draft")
    path = parent.directory / "classes.yaml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    head, _, tail = text.rpartition(old)
    path.write_text(head + new + tail, encoding="utf-8")
    sources.reads.clear()

    blockers = parent.verify().blockers

    assert len(blockers) == 1
    assert "classes.yaml" in blockers[0]
    assert reason in blockers[0]
    with pytest.raises(ManagedDatasetError, match=reason):
        parent.update(output=tmp_path / "next")
    assert sources.reads == []
    assert not (tmp_path / "next").exists()


def test_update_carries_reviewed_expectations_by_registry_number(sources: Sources, tmp_path: Path) -> None:
    sources.registry = registry()
    parent = initialize(tmp_path / "draft")
    reviewed = [
        {
            "api": {"id": 42, "number": 8, "name": "bus", "threshold": 0.25},
            "retired": False,
            "old_names": [],
            "is_empty": True,
        },
        {
            "api": {"id": 93, "number": 7, "name": "car", "threshold": 0.5},
            "retired": False,
            "old_names": ["auto"],
            "is_empty": False,
        },
    ]
    (parent.directory / "classes.yaml").write_text(yaml.safe_dump({"classes": reviewed}), encoding="utf-8")
    sources.registry = [
        ApiClass.model_validate({"id": 5, "number": 9, "name": "truck", "threshold": 0.75}),
        *registry(),
    ]

    child = parent.update(output=tmp_path / "next")

    assert load_classes(child.directory) == [
        {
            "api": {"id": 93, "number": 7, "name": "new", "threshold": 0.5, "color": "#00ff00"},
            "retired": False,
            "old_names": ["auto", "car"],
            "is_empty": False,
        },
        {
            "api": {"id": 42, "number": 8, "name": "bus", "threshold": 0.25, "techClass": True},
            "retired": False,
            "old_names": [],
            "is_empty": True,
        },
        {
            "api": {"id": 5, "number": 9, "name": "truck", "threshold": 0.75},
            "retired": False,
            "old_names": [],
            "is_empty": False,
        },
    ]
    assert load_classes(parent.directory) == reviewed


@pytest.mark.usefixtures("sources")
def test_saved_classes_accept_a_retired_record_with_name_history(tmp_path: Path) -> None:
    parent = initialize(tmp_path / "draft")
    retired = {
        "api": {"id": 42, "number": 8, "name": "bus", "threshold": 0.25, "fleet": {"depot": "north"}},
        "retired": True,
        "old_names": ["coach", "minibus"],
        "is_empty": True,
    }
    (parent.directory / "classes.yaml").write_text(yaml.safe_dump({"classes": [retired]}), encoding="utf-8")

    result = parent.verify()

    assert result.archive_count == 6
    assert not any("classes.yaml" in blocker for blocker in result.blockers)


def _reopen_job(sources: Sources) -> None:
    sources.jobs[20] = [job(200, state="rejected")]


def test_failed_write_leaves_the_previous_generation_usable(
    sources: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = initialize(tmp_path / "draft")
    _reopen_job(sources)
    write = Path.write_bytes

    def full_disk(path: Path, data: bytes) -> int:
        if path.name == "classes.yaml":
            raise OSError(28, "No space left on device")
        return write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", full_disk)
        with pytest.raises(ManagedDatasetError, match="Cannot write managed draft"):
            parent.update(output=tmp_path / "next")

    assert [path.name for path in tmp_path.iterdir()] == ["draft"]
    child = parent.update(output=tmp_path / "next")
    assert f"1,20,completed,{STAMP},read,200,annotation,0,10,acceptance,rejected,{STAMP}\n" in tasks_text(
        child.directory
    )


@pytest.mark.parametrize("damaged", ["snapshot.yaml", "tasks.csv", "classes.yaml"])
def test_generation_that_does_not_read_back_is_never_installed(
    sources: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damaged: str
) -> None:
    sources.registry = registry()
    parent = initialize(tmp_path / "draft")
    _reopen_job(sources)
    write = Path.write_bytes

    def torn(path: Path, data: bytes) -> int:
        return write(path, data[: len(data) // 2] if path.name == damaged else data)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", torn)
        with pytest.raises(ManagedDatasetError, match=damaged) as refused:
            parent.update(output=tmp_path / "next")
        with pytest.raises(ManagedDatasetError, match=damaged):
            initialize(tmp_path / "fresh")

    assert str(tmp_path / "next" / damaged) in str(refused.value)
    assert ".cveta2-managed-" not in str(refused.value)

    assert [path.name for path in tmp_path.iterdir()] == ["draft"]
    assert parent.update(output=tmp_path / "next").directory.is_dir()


def test_failed_registry_read_leaves_the_previous_generation_usable(
    sources: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources.registry = registry()
    parent = initialize(tmp_path / "draft")
    before = {name: (parent.directory / name).read_bytes() for name in ROOT_FILES}

    def unavailable(_url: str) -> list[ApiClass]:
        raise ManagedDatasetError("Class API is unavailable.")

    with monkeypatch.context() as patch:
        patch.setattr(sources, "fetch_registry", unavailable)
        with pytest.raises(ManagedDatasetError, match="Class API is unavailable"):
            parent.update(output=tmp_path / "next")

    assert [path.name for path in tmp_path.iterdir()] == ["draft"]
    assert {name: (parent.directory / name).read_bytes() for name in ROOT_FILES} == before
    assert load_classes(parent.update(output=tmp_path / "next").directory) == load_classes(parent.directory)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"\xff\xfe", "tasks.csv: cannot parse CSV (UnicodeDecodeError)."),
        (TASKS_HEADER.encode() + b"1,81\x00\n", "tasks.csv: CSV contains a NUL byte."),
        (TASKS_HEADER.encode() + b'1,81,"completed\n', "tasks.csv: cannot parse CSV (Error)."),
        (b"", "tasks.csv: the CSV header must be source_index,task_id,task_status,task_updated_at,outcome,job_id,"),
    ],
    ids=["not-utf-8", "nul-byte", "unterminated-quote", "empty-file"],
)
@pytest.mark.usefixtures("sources")
def test_unreadable_task_inventory_is_refused_by_verify_and_update(tmp_path: Path, content: bytes, reason: str) -> None:
    parent = initialize(tmp_path / "draft")
    (parent.directory / "tasks.csv").write_bytes(content)

    blockers = parent.verify().blockers

    assert len(blockers) == 1
    assert str(parent.directory) + "/" + reason in blockers[0]
    with pytest.raises(ManagedDatasetError, match=re.escape(reason)):
        parent.update(output=tmp_path / "next")
    assert not (tmp_path / "next").exists()


def test_registry_that_repeats_a_number_stops_init_and_update(sources: Sources, tmp_path: Path) -> None:
    sources.registry = registry()
    parent = initialize(tmp_path / "draft")
    sources.registry = [
        *registry(),
        ApiClass.model_validate({"id": 7, "number": 8, "name": "coach", "threshold": 0.5}),
    ]

    with pytest.raises(ManagedDatasetError, match="one registry number more than once"):
        parent.update(output=tmp_path / "next")
    with pytest.raises(ManagedDatasetError, match="one registry number more than once"):
        initialize(tmp_path / "fresh")

    assert [path.name for path in tmp_path.iterdir()] == ["draft"]


def test_generated_yaml_keeps_readable_names_and_documented_field_order(sources: Sources, tmp_path: Path) -> None:
    sources.registry = [ApiClass.model_validate({"id": 3, "number": 0, "name": "Кромка", "threshold": 0.5})]

    output = initialize(tmp_path / "draft").directory

    assert (output / "classes.yaml").read_text(encoding="utf-8") == (
        "classes:\n"
        "- api:\n"
        "    id: 3\n"
        "    number: 0\n"
        "    name: Кромка\n"
        "    threshold: 0.5\n"
        "  retired: false\n"
        "  old_names: []\n"
        "  is_empty: false\n"
    )
    snapshot = yaml.safe_load((output / "snapshot.yaml").read_text(encoding="utf-8"))
    assert list(snapshot) == ["format", "schema_version", "observed_at", "expected_parent", "sources", "extended"]
