"""Managed fetches promote completed annotation after the class registry and before the first inventory."""

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from cveta2 import ManagedDataset
from cveta2.application.use_cases.managed_fetch import promote_sources
from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.metadata import CvatProjectSource, ManagedDatasetError, S3CsvSource
from cveta2.domain.managed.snapshot import ObservedJob
from cveta2.interfaces.cli import main
from tests.managed.test_init import FIRST, SECOND, Sources, initialize, regular_job


@pytest.fixture
def sources(monkeypatch: pytest.MonkeyPatch) -> Sources:
    reader = Sources()
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    return reader


@pytest.fixture
def live(sources: Sources) -> Sources:
    """Name the same reader as the update suites do."""
    return sources


def _ready_job(task: int) -> ObservedJob:
    """Describe a regular job whose annotation is ready and not yet accepted."""
    return regular_job(task).model_copy(update={"stage": "annotation", "state": "completed"})


def _promotions(reader: Sources) -> list[str]:
    return [call for call in reader.calls if call.startswith("promote")]


def test_init_promotes_after_the_registry_and_before_the_first_inventory(sources: Sources, tmp_path: Path) -> None:
    initialize(tmp_path / "draft")
    assert sources.calls[:2] == ["registry", "promote 7"]
    assert all(call.startswith("inspect") for call in sources.calls[2:])


def test_init_opt_out_never_promotes(sources: Sources, tmp_path: Path) -> None:
    initialize(tmp_path / "draft", skip_validation=False)
    assert not _promotions(sources)


def test_init_reads_a_promoted_task_as_completed(sources: Sources, tmp_path: Path) -> None:
    sources.jobs[21] = [_ready_job(21)]
    initialize(tmp_path / "on")
    assert "wait" in pd.read_csv(tmp_path / "on" / "dataset.csv").instance_label.tolist()
    sources.jobs[21] = [_ready_job(21)]
    initialize(tmp_path / "off", skip_validation=False)
    assert pd.read_csv(tmp_path / "off" / "extended/in_progress.csv.tar.gz").instance_label.tolist() == ["wait"]


def test_a_registry_with_a_repeated_number_stops_before_promotion(sources: Sources, tmp_path: Path) -> None:
    sources.registry = [
        ApiClass.model_validate({"id": 107, "number": 7, "name": "car", "threshold": 0.5}),
        ApiClass.model_validate({"id": 108, "number": 7, "name": "bus", "threshold": 0.5}),
    ]
    with pytest.raises(ManagedDatasetError, match="more than once"):
        initialize(tmp_path / "draft")
    assert sources.calls == ["registry"]


def test_s3_only_dataset_never_calls_promotion(sources: Sources, tmp_path: Path) -> None:
    ManagedDataset.init(
        tmp_path / "draft",
        reference="Quality/Steel/defects",
        api_url="https://registry.example/classes",
        sources=[FIRST, SECOND],
    )
    assert not _promotions(sources)


@pytest.mark.parametrize("opted_out", [False, True])
def test_cli_init_flag(sources: Sources, tmp_path: Path, *, opted_out: bool) -> None:
    main(
        [
            "dataset",
            "init",
            str(tmp_path / "d"),
            "--clearml-project",
            "Quality/Steel",
            "--dataset-name",
            "defects",
            "--api-url",
            "https://registry.example/classes",
            "--source",
            "cvat:7",
            *(["--no-skip-validation"] if opted_out else []),
        ]
    )
    assert ("promote 7" in sources.calls) is not opted_out


def test_update_promotes_after_the_registry_and_rereads_the_promoted_task(live: Sources, tmp_path: Path) -> None:
    live.jobs[21] = [_ready_job(21)]
    parent = initialize(tmp_path / "parent", skip_validation=False)
    live.jobs[21] = [_ready_job(21)]
    live.calls.clear()
    live.reads.clear()
    main(["dataset", "update", "--from-dir", str(parent.directory), "--output", str(tmp_path / "next")])
    assert live.calls[:2] == ["registry", "promote 7"]
    assert live.reads == [21]
    assert "wait" in pd.read_csv(tmp_path / "next" / "dataset.csv").instance_label.tolist()


def test_update_opt_out_keeps_the_no_read_path(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "parent")
    live.calls.clear()
    live.reads.clear()
    main(
        [
            "dataset",
            "update",
            "--from-dir",
            str(parent.directory),
            "--output",
            str(tmp_path / "next"),
            "--no-skip-validation",
        ]
    )
    assert not _promotions(live)
    assert live.reads == []


def test_python_update_methods_forward_the_keyword(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "parent")
    live.calls.clear()
    parent.update(output=tmp_path / "a", skip_validation=False)
    assert not _promotions(live)
    with patch("cveta2.composition.managed_update.update_remote", return_value=parent.directory) as remote:
        ManagedDataset.update_from("Quality/Steel/defects", skip_validation=False)
    assert remote.call_args.args[3].skip_validation is False


def test_python_init_promotes_by_default(sources: Sources, tmp_path: Path) -> None:
    ManagedDataset.init(
        tmp_path / "draft",
        reference="Quality/Steel/defects",
        api_url="https://registry.example/classes",
        sources=["cvat:7"],
    )
    assert _promotions(sources) == ["promote 7"]


def test_python_update_promotes_by_default(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "parent")
    live.calls.clear()
    parent.update(output=tmp_path / "next")
    assert _promotions(live) == ["promote 7"]


@pytest.mark.usefixtures("live")
def test_python_update_from_promotes_by_default(tmp_path: Path) -> None:
    parent = initialize(tmp_path / "parent")
    with patch("cveta2.composition.managed_update.update_remote", return_value=parent.directory) as remote:
        ManagedDataset.update_from("Quality/Steel/defects")
    assert remote.call_args.args[3].skip_validation is True


def test_every_declared_project_is_promoted_in_one_call_in_declared_order() -> None:
    reader = Sources()
    promote_sources(
        reader,
        [
            CvatProjectSource(type="cvat-project", project_id=7),
            S3CsvSource(type="s3-csv", uri=FIRST),
            CvatProjectSource(type="cvat-project", project_id=8),
        ],
    )
    assert reader.calls == ["promote 7 8"]


@pytest.mark.usefixtures("live")
@pytest.mark.parametrize("opted_out", [False, True])
def test_cli_update_by_reference_forwards_the_flag(tmp_path: Path, *, opted_out: bool) -> None:
    parent = initialize(tmp_path / "parent")
    with patch("cveta2.composition.managed_update.update_remote", return_value=parent.directory) as remote:
        main(["dataset", "update", "Quality/Steel/defects", *(["--no-skip-validation"] if opted_out else [])])
    assert remote.call_args.args[3].skip_validation is not opted_out


@pytest.mark.parametrize(
    "command",
    [
        [
            "dataset",
            "init",
            "d",
            "--clearml-project",
            "p",
            "--dataset-name",
            "n",
            "--api-url",
            "https://r.example",
            "--source",
            "cvat:7",
        ],
        ["dataset", "update", "--from-dir", "d"],
    ],
)
def test_dataset_commands_reject_the_removed_flag(command: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main([*command, "--skip-validation"])
    assert caught.value.code == 2
    assert "--skip-validation" in capsys.readouterr().err
