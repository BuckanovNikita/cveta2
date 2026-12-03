"""Exercise the shared managed API and CLI over a relocated payload."""

import io
import socket
import tarfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from cveta2 import CSV_COLUMNS, Cveta2Error
from cveta2.interfaces.cli import main
from tests.managed.layout import save_classes, tasks_csv

if TYPE_CHECKING:
    from cveta2.adapters.execution.progress import ProgressEvent

_METADATA = """\
format: cveta2-managed
schema_version: 2
clearml: {project: Quality/Steel, dataset: defects}
api_url: https://registry.example/classes
sources:
  - {type: s3-csv, uri: 's3://example-bucket/annotations/extra.csv'}
  - {type: cvat-project, project_id: 123}
images:
  local_root: [/publisher/cache/images/Steel.123]
classes:
  "-1": {name: "Нет дефектов", is_empty: true}
  "0": {name: "Кромка", is_empty: false}
"""
_SNAPSHOT = """\
format: cveta2-managed-snapshot
schema_version: 4
observed_at: '2026-01-01T00:00:00Z'
expected_parent: null
sources:
  - {type: s3-csv, uri: 's3://example-bucket/annotations/extra.csv', etag: v1}
  - type: cvat-project
    project_id: 123
    host: https://cvat.example
    organization: null
    ignored_task_ids: []
extended:
  raw: false
  save_tasks: false
  archives:
    - extended/obsolete.csv.tar.gz
    - extended/in_progress.csv.tar.gz
    - extended/deleted.csv.tar.gz
"""
_REGISTRY = (
    {"id": 1, "number": -1, "name": "Нет дефектов", "threshold": 0.5},
    {"id": 2, "number": 0, "name": "Кромка", "threshold": 0.5},
)
_DATASET_CSV = """\
image_name,image_width,image_height,instance_shape,instance_label,bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br,split,image_path
positive.jpg,100,100,box,Кромка,10,10,40,40,train,/publisher/cache/images/Steel.123/positive.jpg
negative.jpg,100,100,none,,,,,,val,/publisher/cache/images/Steel.123/negative.jpg
"""


@pytest.fixture
def relocated_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def reject_network(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Offline verification attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", reject_network)
    monkeypatch.setattr(socket, "getaddrinfo", reject_network)
    original = tmp_path / "original"
    extended = original / "extended"
    extended.mkdir(parents=True)
    (original / "dataset.yaml").write_text(_METADATA, encoding="utf-8")
    (original / "snapshot.yaml").write_text(_SNAPSHOT, encoding="utf-8")
    (original / "tasks.csv").write_text(tasks_csv([]), encoding="utf-8")
    save_classes(original, _REGISTRY)
    (original / "dataset.csv").write_text(_DATASET_CSV, encoding="utf-8")
    header = (",".join(CSV_COLUMNS) + "\n").encode()
    for basename in ("obsolete.csv", "in_progress.csv", "deleted.csv"):
        member = tarfile.TarInfo(basename)
        member.size = len(header)
        with tarfile.open(extended / f"{basename}.tar.gz", "w:gz") as archive:
            archive.addfile(member, io.BytesIO(header))
    return original.rename(tmp_path / "relocated dataset")


def test_open_and_in_memory_parsing_share_typed_metadata(relocated_dataset: Path) -> None:
    from cveta2 import ManagedDataset
    from cveta2.api import ManagedDataset as CompatibilityExport
    from cveta2.interfaces.managed_dataset import ManagedDataset as CanonicalExport

    assert ManagedDataset is CompatibilityExport is CanonicalExport
    dataset = ManagedDataset.open(str(relocated_dataset))
    metadata = dataset.metadata
    assert metadata == ManagedDataset.parse_yaml(_METADATA.encode()) == ManagedDataset.parse_yaml(_METADATA)
    assert [source.type for source in metadata.sources] == ["s3-csv", "cvat-project"]
    assert metadata.classes is not None
    assert metadata.classes["-1"].is_empty is True
    assert metadata.classes["0"].name == "Кромка"


def test_metadata_rereads_edited_yaml_and_preserves_omitted_and_empty_classes(relocated_dataset: Path) -> None:
    from cveta2 import ManagedDataset

    dataset = ManagedDataset.open(relocated_dataset)
    initial = dataset.metadata
    metadata_path = relocated_dataset / "dataset.yaml"
    without_classes = _METADATA.partition("classes:\n")[0]
    metadata_path.write_text(without_classes, encoding="utf-8")
    assert dataset.metadata.classes is None
    metadata_path.write_text(f"{without_classes}classes: {{}}\n", encoding="utf-8")
    assert dataset.metadata.classes == {}
    assert initial.classes


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("classes: [", "line"),
        (_METADATA + "schema_version: 1\n", "schema_version"),
        (_METADATA.replace("is_empty: true", 'is_empty: "true"'), "is_empty"),
    ],
    ids=("malformed", "duplicate-key", "invalid-type"),
)
def test_parse_yaml_rejects_malformed_metadata(text: str, field: str) -> None:
    from cveta2 import ManagedDataset

    with pytest.raises(Cveta2Error, match=field):
        ManagedDataset.parse_yaml(text)


def test_open_reports_missing_metadata(tmp_path: Path) -> None:
    from cveta2 import ManagedDataset

    with pytest.raises(Cveta2Error, match=r"dataset\.yaml") as error:
        ManagedDataset.open(tmp_path)
    assert str(tmp_path) in str(error.value)


def test_public_api_and_cli_verify_a_relocated_dataset_offline(
    relocated_dataset: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from cveta2 import ManagedDataset

    dataset = ManagedDataset.open(relocated_dataset)
    progress: list[ProgressEvent] = []
    with ManagedDataset.observe_progress(progress.append):
        result = dataset.verify()
    assert result.ready
    assert result.row_count == 2
    assert result.archive_count == 3
    assert not result.blockers
    assert {event.status for event in progress} >= {"started", "finished"}
    assert all(event.elapsed >= 0.0 for event in progress)

    main(["dataset", "verify", str(relocated_dataset)])
    captured = capsys.readouterr()
    assert "Проверка архивов · 3/3 · finished" in captured.out
    assert str(relocated_dataset) in captured.out
    assert "Строк — 2" in captured.out
    assert "архивов — 3" in captured.out


def test_cli_verify_reports_declared_missing_archive(
    relocated_dataset: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = relocated_dataset / "extended" / "deleted.csv.tar.gz"
    archive.unlink()

    with pytest.raises(SystemExit) as error:
        main(["dataset", "verify", str(relocated_dataset)])

    assert isinstance(error.value.code, str)
    captured = capsys.readouterr()
    assert captured.out
    assert archive.name in captured.out


def test_verify_reloads_class_dictionary_after_open(relocated_dataset: Path) -> None:
    from cveta2 import ManagedDataset

    dataset = ManagedDataset.open(relocated_dataset)
    edited = _METADATA.replace('name: "Кромка", is_empty: false', 'name: "Кромка", is_empty: true')
    (relocated_dataset / "dataset.yaml").write_text(edited, encoding="utf-8")

    result = dataset.verify()
    assert not result.ready
    assert "class_presence_mismatch" in {finding.code for finding in result.findings}


def test_verify_reports_progress_while_a_file_read_is_held(
    relocated_dataset: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2 import ManagedDataset

    dataset = ManagedDataset.open(relocated_dataset)
    original_read = Path.read_bytes
    metadata_read_waiting = threading.Event()

    def observe(event: "ProgressEvent") -> None:
        if "dataset.yaml" in event.stage and event.status == "waiting" and event.elapsed > 0:
            metadata_read_waiting.set()

    def wait_on_metadata_read(path: Path) -> bytes:
        if path.name == "dataset.yaml":
            assert metadata_read_waiting.wait(3)
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", wait_on_metadata_read)
    with ManagedDataset.observe_progress(observe, interval=0.01):
        assert dataset.verify().ready
