"""Offline verification of a relocated managed payload and its fetch archives."""

from __future__ import annotations

import gzip
import io
import tarfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
import pytest
import yaml

from cveta2 import CSV_COLUMNS, ManagedDataset
from cveta2.adapters.files import managed_archives
from cveta2.adapters.files.managed_archives import write_extended_csv
from tests.managed.layout import ROOT_FILES, load_fetch, save_classes, save_fetch
from tests.managed.test_init import regular_job
from tests.managed.test_progress import hold_terminal

if TYPE_CHECKING:
    from collections.abc import Callable

_ARCHIVES = (
    "extended/obsolete.csv.tar.gz",
    "extended/in_progress.csv.tar.gz",
    "extended/deleted.csv.tar.gz",
)


def _archive(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))


@pytest.fixture
def payload(tmp_path: Path) -> Path:
    directory = tmp_path / "download"
    directory.mkdir()
    (directory / "dataset.yaml").write_text(
        """\
format: cveta2-managed
schema_version: 2
clearml: {project: Quality/Steel, dataset: defects}
api_url: https://registry.example/classes
sources: [{type: s3-csv, uri: 's3://example-bucket/annotations/extra.csv'}]
images: {local_root: [/cache-unmounted/images/quality/Steel.123]}
""",
        encoding="utf-8",
    )
    save_fetch(
        directory,
        {
            "format": "cveta2-managed-snapshot",
            "schema_version": 4,
            "observed_at": "2026-01-01T00:00:00Z",
            "expected_parent": None,
            "sources": [{"type": "s3-csv", "uri": "s3://example-bucket/annotations/extra.csv", "etag": "v1"}],
            "extended": {"raw": False, "save_tasks": False, "archives": list(_ARCHIVES)},
        },
    )
    save_classes(
        directory,
        [
            {"id": 1, "number": -1, "name": "Нет дефектов", "threshold": 0.5},
            {"id": 2, "number": 0, "name": "Кромка", "threshold": 0.5},
        ],
        empty=[-1],
    )
    (directory / "dataset.csv").write_text(
        "image_name,image_width,image_height,instance_shape,instance_label,"
        "bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br,split,s3_image_path,image_path\n"
        "steel.jpg,20,20,box,Кромка,2,2,12,12,train,production/steel.jpg,/cache-unmounted/steel.jpg\n",
        encoding="utf-8",
    )
    csv_header = (",".join(CSV_COLUMNS) + "\n").encode()
    for relative in _ARCHIVES:
        path = directory / relative
        _archive(path, {path.name.removesuffix(".tar.gz"): csv_header})
    return directory


def test_verify_relocated_payload_with_unmounted_images(payload: Path) -> None:
    relocated = payload.rename(payload.with_name("offline-copy"))

    result = ManagedDataset.open(relocated).verify()

    assert result.ready, result
    assert result.blockers == ()
    assert result.row_count == 1
    assert result.archive_count == 3


@pytest.mark.parametrize("broken_file", [*ROOT_FILES[1:], _ARCHIVES[0]])
def test_verify_requires_each_declared_file(payload: Path, broken_file: str) -> None:
    (payload / broken_file).unlink()

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(broken_file in blocker and "missing" in blocker for blocker in result.blockers)


def test_verify_requires_the_definition_of_an_open_dataset(payload: Path) -> None:
    dataset = ManagedDataset.open(payload)
    (payload / "dataset.yaml").unlink()

    result = dataset.verify()

    assert not result.ready
    assert any("dataset.yaml" in blocker and "missing" in blocker for blocker in result.blockers)


@pytest.mark.parametrize(
    ("members", "diagnostic"),
    [
        ({"another.csv": b"image_name\n"}, "obsolete.csv"),
        ({"../obsolete.csv": b"image_name\n"}, "obsolete.csv"),
        ({"obsolete.csv": b"image_name\n", "extra.csv": b"image_name\n"}, "one tar member"),
        ({"obsolete.csv": b"image_name\n"}, "CSV header"),
    ],
)
def test_verify_rejects_malformed_archive(payload: Path, members: dict[str, bytes], diagnostic: str) -> None:
    target = payload / _ARCHIVES[0]
    _archive(target, members)

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(str(target) in blocker and diagnostic in blocker for blocker in result.blockers)


def test_verify_checks_gzip_trailer_after_reading_csv(payload: Path) -> None:
    target = payload / _ARCHIVES[0]
    content = target.read_bytes()
    assert gzip.decompress(content)
    target.write_bytes(content[:-8])

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(str(target) in blocker and "invalid tar.gz" in blocker for blocker in result.blockers)


def _escape_archive_layout(snapshot: dict[str, Any]) -> None:
    snapshot["extended"]["archives"][-1] = "../deleted.csv.tar.gz"


def _drop_deleted_partition(snapshot: dict[str, Any]) -> None:
    snapshot["extended"]["archives"].remove("extended/deleted.csv.tar.gz")


def _claim_raw_table(snapshot: dict[str, Any]) -> None:
    snapshot["extended"]["raw"] = True


def _observe_other_source(snapshot: dict[str, Any]) -> None:
    snapshot["sources"][0]["uri"] = "s3://example-bucket/annotations/other.csv"


@pytest.mark.parametrize(
    ("change", "blocker"),
    [
        (_escape_archive_layout, "invalid path"),
        (_drop_deleted_partition, "missing required partition"),
        (_claim_raw_table, "extended.raw"),
        (_observe_other_source, "ordered sources"),
    ],
)
def test_verify_rejects_inconsistent_snapshot(
    payload: Path, change: Callable[[dict[str, Any]], None], blocker: str
) -> None:
    snapshot = load_fetch(payload)
    change(snapshot)
    save_fetch(payload, snapshot)

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(blocker in message for message in result.blockers)


@pytest.mark.parametrize(
    ("name", "original", "replacement", "finding"),
    [
        ("dataset.csv", "Кромка", "Царапина", "unknown_class"),
        ("dataset.csv", ",train,", ",,", "pending_split"),
        ("dataset.csv", ",train,", ",validation,", "invalid_split"),
        ("classes.yaml", "is_empty: true", "is_empty: false", "missing_class"),
        ("classes.yaml", "is_empty: false", "is_empty: true", "forbidden_class"),
    ],
)
def test_verify_reports_findings_against_published_rows(
    payload: Path, name: str, original: str, replacement: str, finding: str
) -> None:
    target = payload / name
    target.write_text(target.read_text(encoding="utf-8").replace(original, replacement), encoding="utf-8")

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(issue.code == finding for issue in result.findings)


def test_verify_rejects_an_archive_directory_symlink(payload: Path) -> None:
    moved = (payload / "extended").rename(payload.with_name("other-archives"))
    (payload / "extended").symlink_to(moved, target_is_directory=True)

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert result.archive_count == 0
    assert any("payload paths must use regular directories" in message for message in result.blockers)


def test_extended_writes_deterministic_pandas_readable_csv(tmp_path: Path) -> None:
    relative = "extended/.tasks/task_123.csv.tar.gz"
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    table = pd.DataFrame([{"image_name": "steel.jpg", "instance_label": "Кромка", "task_id": 123}], columns=CSV_COLUMNS)

    write_extended_csv(first, relative, table)
    write_extended_csv(second, relative, table)

    assert (first / relative).read_bytes() == (second / relative).read_bytes()
    assert list((first / "extended" / ".tasks").iterdir()) == [first / relative]
    parsed = pd.read_csv(first / relative)
    assert list(parsed.columns) == list(CSV_COLUMNS)
    assert parsed.loc[0, "instance_label"] == "Кромка"
    assert parsed.loc[0, "task_id"] == 123


def test_task_only_snapshot_checks_cvat_task_membership_offline(payload: Path) -> None:
    source = {"type": "cvat-project", "project_id": 7}
    definition = yaml.safe_load((payload / "dataset.yaml").read_bytes())
    definition["sources"] = [source]
    (payload / "dataset.yaml").write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    snapshot = load_fetch(payload)
    task = {"task_id": 42, "status": "completed", "updated_at": snapshot["observed_at"], "outcome": "read", "jobs": []}
    snapshot["sources"] = [
        {**source, "host": "https://cvat.example", "organization": None, "ignored_task_ids": [], "tasks": [task]}
    ]
    save_fetch(payload, snapshot)
    rows = pd.read_csv(payload / "dataset.csv")
    rows.assign(task_id=42).to_csv(payload / "dataset.csv", index=False)
    result = ManagedDataset.open(payload).verify()
    assert any(issue.code == "unknown_source_task" for issue in result.findings)
    task["jobs"] = [regular_job(42).model_dump()]
    save_fetch(payload, snapshot)
    assert ManagedDataset.open(payload).verify().ready
    rows.assign(task_id=43).to_csv(payload / "dataset.csv", index=False)
    result = ManagedDataset.open(payload).verify()
    assert any(issue.code == "unknown_source_task" for issue in result.findings)


def test_cli_groups_offline_findings_and_logs_every_image(
    payload: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cveta2.interfaces.cli import main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    csv_path = payload / "dataset.csv"
    frame = pd.read_csv(csv_path).iloc[[0] * 2000].copy()
    frame["image_name"] = [f"affected-{i:04}.jpg" for i in range(2000)]
    frame["split"] = ""
    pd.concat([frame, frame.iloc[:1]], ignore_index=True).to_csv(csv_path, index=False)

    with pytest.raises(SystemExit):
        main(["dataset", "verify", str(payload)])

    output = capsys.readouterr().out
    assert "pending_split | 2000 изображений" in output
    log = Path(output.splitlines()[-1].removeprefix("Журнал: "))
    diagnostics = log.read_text(encoding="utf-8")
    assert all(f"affected-{i:04}.jpg" in diagnostics for i in range(2000))


def test_cli_verify_on_a_terminal_shows_elapsed_time_while_the_first_archive_read_is_held(
    payload: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.interfaces.cli import main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    terminal = hold_terminal(monkeypatch, _ARCHIVES[0])
    read_member = managed_archives._read_member

    def hold_first_archive(target: Path, expected: str) -> bytes:
        if target.name == Path(_ARCHIVES[0]).name:
            assert terminal.updated.wait(3)
        return read_member(target, expected)

    monkeypatch.setattr(managed_archives, "_read_member", hold_first_archive)
    with ManagedDataset.observe_progress(interval=0.01):
        main(["dataset", "verify", str(payload)])

    assert all(f"0/{len(_ARCHIVES)}" in frame for frame in terminal.frames())
    assert len(terminal.timers()) >= 2
    output = terminal.getvalue()
    assert f"Проверка архивов · {len(_ARCHIVES)}/{len(_ARCHIVES)} · finished" in output
    assert "Локальная проверка" in output


_HEADER = (
    "image_name,image_width,image_height,instance_shape,instance_label,bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br,split\n"
)


def _expect_car_and_forbid_bus(payload: Path, *rows: str) -> None:
    save_classes(
        payload,
        [
            {"id": 11, "number": 7, "name": "car", "threshold": 0.5},
            {"id": 12, "number": 8, "name": "bus", "threshold": 0.5},
        ],
        empty=[8],
    )
    (payload / "dataset.csv").write_text(_HEADER + "".join(rows), encoding="utf-8")


def test_saved_expectations_pass_a_car_box_and_report_a_bus_box_with_the_missing_car(payload: Path) -> None:
    _expect_car_and_forbid_bus(payload, "road.jpg,20,20,box,car,2,2,12,12,train\n")
    assert ManagedDataset.open(payload).verify().ready

    _expect_car_and_forbid_bus(payload, "road.jpg,20,20,box,bus,2,2,12,12,train\n")
    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert [(issue.code, issue.row_position) for issue in result.findings] == [
        ("forbidden_class", 0),
        ("missing_class", None),
    ]
    assert result.image_names[0] == "road.jpg"
    assert "class 8 'bus'" in result.findings[0].message
    assert "class 7 'car'" in result.findings[1].message


@pytest.mark.parametrize("independent", [False, True])
def test_the_only_car_and_a_bus_on_one_image_report_both_findings(payload: Path, *, independent: bool) -> None:
    extra = "road.jpg,20,20,box,car,12,2,4,12,train\n" if independent else ""
    _expect_car_and_forbid_bus(
        payload,
        "road.jpg,20,20,box,car,2,2,12,12,train\n",
        "road.jpg,20,20,box,bus,4,4,14,14,train\n",
        extra,
        "sky.jpg,20,20,none,,,,,,train\n",
    )

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    codes = {(issue.code, issue.row_position) for issue in result.findings if issue.severity == "error"}
    assert {("forbidden_class", 1), ("missing_class", None)} <= codes
    assert (("invalid_box_area", 2) in codes) is independent


def test_a_dataset_yaml_with_the_retired_frozen_classes_block_is_refused(payload: Path) -> None:
    metadata = payload / "dataset.yaml"
    metadata.write_text(
        metadata.read_text(encoding="utf-8") + 'classes: {"0": {name: Кромка, is_empty: false}}\n', encoding="utf-8"
    )

    result = ManagedDataset(payload).verify()

    assert not result.ready
    assert "classes.yaml" in result.blockers[0]
    assert "remove the classes block" in result.blockers[0]


def test_a_box_that_publication_would_clip_still_counts_for_its_class(payload: Path) -> None:
    _expect_car_and_forbid_bus(payload, "road.jpg,20,20,box,car,-2,2,12,24,train\n")

    result = ManagedDataset.open(payload).verify()

    codes = {issue.code for issue in result.findings}
    assert "negative_coordinate" in codes
    assert "missing_class" not in codes


def test_a_structural_csv_error_is_not_buried_under_missing_classes(payload: Path) -> None:
    rows = pd.read_csv(payload / "dataset.csv")
    rows.drop(columns="instance_label").to_csv(payload / "dataset.csv", index=False)

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    codes = {issue.code for issue in result.findings}
    assert "missing_class" not in codes
    assert codes & {"missing_column", "missing_columns"}, codes


def test_an_unknown_source_task_does_not_hide_its_box_from_the_class_count(payload: Path) -> None:
    source = {"type": "cvat-project", "project_id": 7}
    definition = yaml.safe_load((payload / "dataset.yaml").read_bytes())
    definition["sources"] = [source]
    (payload / "dataset.yaml").write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    snapshot = load_fetch(payload)
    snapshot["sources"] = [
        {**source, "host": "https://cvat.example", "organization": None, "ignored_task_ids": [], "tasks": []}
    ]
    save_fetch(payload, snapshot)

    result = ManagedDataset.open(payload).verify()

    codes = {issue.code for issue in result.findings}
    assert "unknown_source_task" in codes
    assert "missing_class" not in codes
