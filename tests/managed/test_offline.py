"""Offline verification of a relocated managed payload and its fetch archives."""

from __future__ import annotations

import gzip
import io
import tarfile
from pathlib import Path

import pandas as pd
import pytest
import yaml

from cveta2 import CSV_COLUMNS, ManagedDataset
from cveta2.adapters.files.managed_archives import write_extended_csv
from tests.managed.test_init import regular_job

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
schema_version: 1
clearml: {project: Quality/Steel, dataset: defects}
api_url: https://registry.example/classes
sources: [{type: s3-csv, uri: 's3://example-bucket/annotations/extra.csv'}]
images: {local_root: [/cache-unmounted/images/quality/Steel.123]}
classes:
  "-1": {name: "Нет дефектов", is_empty: true}
  "0": {name: "Кромка", is_empty: false}
""",
        encoding="utf-8",
    )
    (directory / "tasks.yaml").write_text(
        """\
format: cveta2-managed-snapshot
schema_version: 1
observed_at: '2026-01-01T00:00:00Z'
expected_parent: null
sources: [{type: s3-csv, uri: 's3://example-bucket/annotations/extra.csv', etag: v1}]
candidates:
  - image_name: steel.jpg
    source_index: 0
    task_id: null
    outcome: live
    digest: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
    winner: true
  - image_name: curated.jpg
    source_index: 0
    task_id: null
    outcome: live
    digest: 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
    winner: true
extended:
  raw: false
  save_tasks: false
  archives: [extended/obsolete.csv.tar.gz, extended/in_progress.csv.tar.gz, extended/deleted.csv.tar.gz]
""",
        encoding="utf-8",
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


@pytest.mark.parametrize("broken_file", ["dataset.csv", "tasks.yaml", "extended/obsolete.csv.tar.gz"])
def test_verify_requires_each_declared_file(payload: Path, broken_file: str) -> None:
    (payload / broken_file).unlink()

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(broken_file in blocker and "missing" in blocker for blocker in result.blockers)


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


@pytest.mark.parametrize(
    ("name", "original", "replacement", "blocker"),
    [
        ("tasks.yaml", "extended/deleted.csv.tar.gz]", "../deleted.csv.tar.gz]", "invalid path"),
        ("tasks.yaml", ", extended/deleted.csv.tar.gz]", "]", "missing required partition"),
        ("tasks.yaml", "raw: false", "raw: true", "extended.raw"),
        ("tasks.yaml", "annotations/extra.csv", "annotations/other.csv", "ordered sources"),
    ],
)
def test_verify_rejects_inconsistent_snapshot(
    payload: Path, name: str, original: str, replacement: str, blocker: str
) -> None:
    target = payload / name
    target.write_text(target.read_text(encoding="utf-8").replace(original, replacement), encoding="utf-8")

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any(blocker in message for message in result.blockers)


@pytest.mark.parametrize(
    ("name", "original", "replacement", "finding"),
    [
        ("dataset.csv", "Кромка", "Царапина", "unknown_class"),
        ("dataset.csv", ",train,", ",,", "pending_split"),
        ("dataset.csv", ",train,", ",validation,", "invalid_split"),
        ("dataset.csv", "steel.jpg,20", "unexpected.jpg,20", "missing_live_winner"),
        ("dataset.yaml", "is_empty: false", "is_empty: true", "class_presence_mismatch"),
        ("tasks.yaml", "outcome: live", "outcome: deleted", "missing_live_winner"),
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


def test_verify_rejects_a_candidate_attributed_to_a_task_without_its_frame(payload: Path) -> None:
    metadata = payload / "dataset.yaml"
    definition = yaml.safe_load(metadata.read_bytes())
    source = {"type": "cvat-project", "project_id": 7}
    definition["sources"] = [source]
    metadata.write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    history = payload / "tasks.yaml"
    snapshot = yaml.safe_load(history.read_bytes())
    timestamp = snapshot["observed_at"]
    snapshot["sources"] = [
        {
            **source,
            "host": "https://cvat.example",
            "organization": None,
            "labels_digest": "labels",
            "ignored_task_ids": [],
            "tasks": [
                {
                    "task_id": 42,
                    "status": "completed",
                    "updated_at": timestamp,
                    "outcome": "read",
                    "jobs": [],
                    "frames": [
                        {
                            "image_name": "curated.jpg",
                            "deleted": False,
                            "completed": True,
                            "width": 20,
                            "height": 20,
                            "digest": "b" * 64,
                        }
                    ],
                }
            ],
        }
    ]
    for candidate in snapshot["candidates"]:
        candidate["task_id"] = 42
    history.write_text(yaml.safe_dump(snapshot), encoding="utf-8")
    csv = payload / "dataset.csv"
    pd.read_csv(csv).assign(task_id=42).to_csv(csv, index=False)

    result = ManagedDataset.open(payload).verify()

    assert not result.ready
    assert any("steel.jpg" in blocker and "recorded frame" in blocker for blocker in result.blockers)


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
    (payload / "dataset.yaml").write_text(yaml.safe_dump(definition, allow_unicode=True))
    snapshot = yaml.safe_load((payload / "tasks.yaml").read_bytes())
    del snapshot["candidates"]
    snapshot.update(
        schema_version=2,
        sources=[
            {
                **source,
                "host": "https://cvat.example",
                "ignored_task_ids": [],
                "labels_digest": "labels",
                "tasks": [
                    {
                        "task_id": 42,
                        "status": "completed",
                        "outcome": "read",
                        "jobs": [],
                        "updated_at": snapshot["observed_at"],
                    }
                ],
            }
        ],
    )
    (payload / "tasks.yaml").write_text(yaml.safe_dump(snapshot))
    rows = pd.read_csv(payload / "dataset.csv")
    rows.assign(task_id=42).to_csv(payload / "dataset.csv", index=False)
    result = ManagedDataset.open(payload).verify()
    assert any(issue.code == "unknown_source_task" for issue in result.findings)
    snapshot["sources"][0]["tasks"][0]["jobs"] = [regular_job(42).model_dump()]
    (payload / "tasks.yaml").write_text(yaml.safe_dump(snapshot))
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
