"""Initial source fetches through the public managed lifecycle."""

from collections.abc import Sequence
from contextlib import nullcontext
from pathlib import Path

import pandas as pd
import pytest
import yaml

from cveta2 import ManagedDataset
from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.metadata import CvatProjectSource, ManagedDatasetError, ManagedSource
from cveta2.domain.managed.snapshot import ObservedJob, ObservedObject, ObservedProject, ObservedSource
from cveta2.domain.models import CSV_COLUMNS
from cveta2.interfaces.cli import main
from tests.managed.layout import load_fetch

STAMP = "2026-12-01T10:00:00Z"
FIRST = "s3://bucket/first.csv"
SECOND = "s3://bucket/second.csv"


def box(image: str, label: str, task: int | None = None, *, complete: bool = True) -> dict[str, object]:
    return {
        "image_name": image,
        "image_height": 100,
        "image_width": 90,
        "instance_shape": "box",
        "instance_label": label,
        "bbox_x_tl": 1,
        "bbox_y_tl": 2,
        "bbox_x_br": 3,
        "bbox_y_br": 4,
        "task_id": task,
        "task_name": "steel",
        "task_completed": complete,
        "frame_id": 0,
        "job_stage": "acceptance",
        "job_state": "completed",
    }


def regular_job(task: int) -> ObservedJob:
    """Describe the job that supplied a fixture task's rows."""
    return ObservedJob(
        job_id=task * 10,
        type="annotation",
        start_frame=0,
        stop_frame=10,
        stage="acceptance",
        state="in progress" if task == 21 else "completed",
        updated_at=STAMP,
    )


class Sources:
    def __init__(self) -> None:
        """Populate overlapping project and CSV source annotations."""
        self.tasks = {
            12: [box("steel.jpg", "old", 12)],
            20: [box("steel.jpg", "new", 20), box("steel.jpg", "new2", 20)],
            21: [box("unfinished.jpg", "wait", 21, complete=False)],
        }
        self.jobs: dict[int, list[ObservedJob]] = {}
        self.objects = {
            FIRST: [box("steel.jpg", "csv"), box("other.jpg", "first", 0)],
            SECOND: [box("other.jpg", "second")],
        }
        self.roots: list[tuple[Path, ...]] = []
        self.reads: list[int | str] = []
        self.registry: list[ApiClass] = []
        self.ignored: tuple[int, ...] = (11,)
        self.calls: list[str] = []

    def fetch_registry(self, _url: str) -> list[ApiClass]:
        """Return the registry independently of annotation transfers."""
        self.calls.append("registry")
        return list(self.registry)

    def promote_completed(self, sources: Sequence[CvatProjectSource]) -> None:
        """Record the call and move completed annotation-stage fixture jobs, as CVAT would."""
        self.calls.append("promote " + " ".join(str(source.project_id) for source in sources))
        for task, jobs in self.jobs.items():
            if all(job.state == "completed" and job.stage in {"annotation", "acceptance"} for job in jobs):
                self.jobs[task] = [job.model_copy(update={"stage": "acceptance"}) for job in jobs]

    def inspect(self, source: ManagedSource) -> ObservedSource:
        self.calls.append(f"inspect {source.identity[1]}")
        if isinstance(source, CvatProjectSource):
            tasks: list[dict[str, object]] = [
                {
                    "task_id": task,
                    "status": "annotation" if task == 21 else "completed",
                    "outcome": "ignored" if task in self.ignored else "read",
                    "updated_at": STAMP,
                    "jobs": self.jobs.get(task, [regular_job(task)]),
                }
                for task in (*self.ignored, *self.tasks)
            ]
            return ObservedProject.model_validate(
                {
                    **source.model_dump(),
                    "host": "https://cvat.example",
                    "organization": None,
                    "ignored_task_ids": list(self.ignored),
                    "tasks": tasks,
                }
            )
        return ObservedObject.model_validate({**source.model_dump(), "etag": "etag"})

    def read(self, source: ObservedSource, task_id: int | None = None) -> tuple[ObservedSource, pd.DataFrame]:
        if isinstance(source, ObservedObject):
            self.reads.append(source.uri)
            return source, pd.DataFrame(self.objects[source.uri], columns=list(CSV_COLUMNS))
        assert task_id is not None
        self.reads.append(task_id)
        return source, pd.DataFrame(self.tasks[task_id], columns=list(CSV_COLUMNS))


@pytest.fixture
def sources(monkeypatch: pytest.MonkeyPatch) -> Sources:
    reader = Sources()
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    return reader


def initialize(
    output: Path, *, raw: bool = False, save_tasks: bool = False, skip_validation: bool = True
) -> ManagedDataset:
    return ManagedDataset.init(
        output,
        reference="Quality/Steel/defects",
        api_url="https://registry.example/classes",
        sources=[FIRST, "cvat:7", SECOND],
        raw=raw,
        save_tasks=save_tasks,
        skip_validation=skip_validation,
    )


@pytest.mark.parametrize(("raw", "save_tasks"), [(False, False), (True, False), (False, True), (True, True)])
def test_init_records_competing_sources_and_standalone_partitions(
    sources: Sources, tmp_path: Path, *, raw: bool, save_tasks: bool
) -> None:
    output = tmp_path / "draft"
    dataset = initialize(output, raw=raw, save_tasks=save_tasks)
    assert dataset.directory == output
    assert "classes" not in yaml.safe_load((output / "dataset.yaml").read_bytes())
    assert dataset.metadata.clearml.project == "Quality/Steel"
    assert sources.reads == [FIRST, 12, 20, 21, SECOND]
    rows = pd.read_csv(output / "dataset.csv")
    assert set(zip(rows.image_name, rows.instance_label, strict=True)) == {
        ("steel.jpg", "new"),
        ("steel.jpg", "new2"),
        ("other.jpg", "first"),
    }
    assert rows.split.isna().all()
    snap = load_fetch(output)
    assert snap["schema_version"] == 4
    assert {item["task_id"] for item in snap["sources"][1]["tasks"]} == {11, 12, 20, 21}
    assert pd.read_csv(output / "extended/obsolete.csv.tar.gz").instance_label.tolist() == ["old"]
    assert pd.read_csv(output / "extended/in_progress.csv.tar.gz").instance_label.tolist() == ["wait"]
    assert tuple(pd.read_csv(output / "extended/deleted.csv.tar.gz").columns) == CSV_COLUMNS
    assert (output / "extended/raw.csv.tar.gz").exists() == raw
    assert (output / "extended/.tasks/task_20.csv.tar.gz").exists() == save_tasks
    assert set(snap["extended"]["archives"]) == {
        p.relative_to(output).as_posix() for p in (output / "extended").rglob("*.tar.gz")
    }


def test_init_dimension_conflict_reports_sources_and_leaves_retryable_output(sources: Sources, tmp_path: Path) -> None:
    output = tmp_path / "draft"
    sources.objects[FIRST][0]["image_width"] = 200
    with pytest.raises(ManagedDatasetError, match=r"steel.jpg") as error:
        initialize(output)
    assert FIRST in str(error.value)
    assert "7" in str(error.value)
    assert not output.exists()
    sources.objects[FIRST][0]["image_width"] = 90
    initialize(output)


def test_cli_fetches_csv_and_counts_eligible_tasks(
    sources: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "cli-draft"
    main(
        [
            "dataset",
            "init",
            str(output),
            "--clearml-project",
            "Quality/Steel",
            "--dataset-name",
            "defects",
            "--api-url",
            "https://registry.example/classes",
            "--source",
            SECOND,
            "--source",
            "cvat:7",
        ]
    )
    assert "second" in pd.read_csv(output / "dataset.csv").instance_label.tolist()
    assert "Чтение проекта 7 · 3/3 · finished" in capsys.readouterr().out
    assert sources.reads == [SECOND, 12, 20, 21]


def test_cli_rejects_a_dataset_name_that_would_change_the_explicit_project(sources: Sources, tmp_path: Path) -> None:
    output = tmp_path / "draft"
    with pytest.raises(SystemExit, match="--dataset-name"):
        main(
            [
                "dataset",
                "init",
                str(output),
                "--clearml-project",
                "Quality/Steel",
                "--dataset-name",
                "Nested/defects",
                "--api-url",
                "https://registry.example/classes",
                "--source",
                SECOND,
            ]
        )
    assert not output.exists()
    assert sources.reads == []


def test_init_leaves_a_dangling_output_symlink_and_its_target_untouched(sources: Sources, tmp_path: Path) -> None:
    missing = tmp_path / "outside"
    output = tmp_path / "draft"
    output.symlink_to(missing, target_is_directory=True)

    with pytest.raises(ManagedDatasetError, match="draft"):
        initialize(output)

    assert output.readlink() == missing
    assert not missing.exists()
    assert sources.reads == []


@pytest.mark.parametrize("size", [(90, 100), (0, 0)])
def test_reopened_deletion_blocks_csv_fallback_until_cvat_completes(
    sources: Sources, tmp_path: Path, size: tuple[int, int]
) -> None:
    sources.tasks[20] = [
        {
            **box("steel.jpg", "retired", 20),
            "instance_shape": "deleted",
            "image_width": size[0],
            "image_height": size[1],
        }
    ]
    sources.tasks[21] = [box("steel.jpg", "under review", 21, complete=False)]
    output = tmp_path / "reopened"
    initialize(output)
    assert pd.read_csv(output / "dataset.csv").image_name.tolist() == ["other.jpg"]
    reopened = pd.read_csv(output / "extended/in_progress.csv.tar.gz")
    assert set(zip(reopened.task_id, reopened.instance_shape, strict=True)) == {
        (12, "box"),
        (20, "deleted"),
        (21, "box"),
    }
    assert pd.read_csv(output / "extended/deleted.csv.tar.gz").empty


def test_invalid_task_id_stops_after_prior_source_read(sources: Sources, tmp_path: Path) -> None:
    output = tmp_path / "draft"
    sources.objects[SECOND][0]["task_id"] = "1.5"
    with pytest.raises(ManagedDatasetError, match=r"s3://bucket/second.csv, row 2: invalid task_id") as caught:
        initialize(output)
    assert "1.5" not in str(caught.value)
    assert not output.exists()
    sources.objects[SECOND][0]["task_id"] = 0
    initialize(output)
    (output / "review.txt").write_text("keep")
    previous = list(sources.reads)
    with pytest.raises(ManagedDatasetError):
        initialize(output)
    assert sources.reads == previous
    assert (output / "review.txt").read_text() == "keep"
