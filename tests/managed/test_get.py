"""Exercise pinned managed checkouts against a read-only ClearML SDK cache."""

import io
import re
import stat
import sys
import tarfile
import threading
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
import yaml

from cveta2 import CSV_COLUMNS, Cveta2Error, ManagedDataset
from cveta2.interfaces.cli import main
from tests.managed.layout import ROOT_FILES, load_classes, save_classes, save_fetch
from tests.managed.test_progress import hold_terminal

if TYPE_CHECKING:
    from collections.abc import Callable

    from cveta2.adapters.execution.progress import ProgressEvent

_PROJECT = "Quality/Steel"
_NAME = "Surface defects"
_REFERENCE = f"{_PROJECT}/{_NAME}"
_NESTED = "extended/.tasks/task_42.csv.tar.gz"
_ARCHIVES = (
    "extended/obsolete.csv.tar.gz",
    "extended/in_progress.csv.tar.gz",
    "extended/deleted.csv.tar.gz",
    _NESTED,
)
_FILES = (*ROOT_FILES, *_ARCHIVES)
_CLASS = {"id": 3, "number": 3, "name": "scratch", "threshold": 0.5, "color": "#ff0000"}


def _cached_version(directory: Path, version: str) -> Path:
    directory.mkdir()
    sources = [{"type": "cvat-project", "project_id": 7}]
    metadata = {
        "format": "cveta2-managed",
        "schema_version": 2,
        "clearml": {"project": _PROJECT, "dataset": _NAME, "output_uri": f"s3://versions/{version}"},
        "api_url": "https://registry.example/classes",
        "sources": sources,
        "images": {"local_root": []},
        "classes": {},
    }
    timestamp = "2026-01-01T00:00:00Z"
    snapshot = {
        "format": "cveta2-managed-snapshot",
        "schema_version": 4,
        "observed_at": timestamp,
        "expected_parent": "historical-parent-id",
        "extended": {"raw": False, "save_tasks": True, "archives": list(_ARCHIVES)},
        "sources": [
            {
                **sources[0],
                "host": "https://cvat.example",
                "organization": None,
                "ignored_task_ids": [],
                "tasks": [
                    {"task_id": 42, "status": "completed", "updated_at": timestamp, "outcome": "read", "jobs": []},
                ],
            },
        ],
    }
    (directory / "dataset.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    save_fetch(directory, snapshot)
    save_classes(directory, [_CLASS])
    header = (",".join(CSV_COLUMNS) + "\n").encode()
    (directory / "dataset.csv").write_bytes(header)
    for relative in _ARCHIVES:
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        member = tarfile.TarInfo(path.name.removesuffix(".tar.gz"))
        member.size = len(header)
        with tarfile.open(path, "w:gz") as archive:
            archive.addfile(member, io.BytesIO(header))
    for filename in _FILES:
        (directory / filename).chmod(0o444)
    return directory


@dataclass
class _Version:
    id: str
    cache: Path
    project: str = _PROJECT
    name: str = _NAME
    version: str = "1.0.0"
    on_download: "Callable[[str], None] | None" = None
    files: tuple[str, ...] = _FILES

    def is_final(self) -> bool:
        return True

    def list_files(self) -> list[str]:
        return list(self.files)

    def get_local_copy(self, *, files: list[str], use_soft_links: bool, raise_on_error: bool) -> str:
        assert len(files) == 1
        assert not use_soft_links
        assert raise_on_error
        if self.on_download is not None:
            self.on_download(files[0])
        return str(self.cache)


class _DatasetService:
    def __init__(self, base: Path) -> None:
        self.versions = {name: _Version(name, _cached_version(base / f"cache-{name}", name)) for name in ("old", "new")}
        self.latest = "old"
        self.events: list[tuple[str, object]] = []

    def list_datasets(self, **criteria: object) -> list[dict[str, str]]:
        self.events.append(("list", criteria))
        # The SDK lists versions in subprojects as well. A sibling/project
        # name match must not affect version selection.
        return [
            {"project": "Quality/Aluminium", "name": _NAME, "id": "sibling"},
            {"project": _PROJECT, "name": _NAME, "id": self.latest},
        ]

    def get(self, **criteria: object) -> _Version:
        self.events.append(("get", criteria))
        if version := criteria.get("dataset_id"):
            return self.versions[str(version)]
        assert criteria.get("dataset_project") == _PROJECT
        assert criteria.get("dataset_name") == _NAME
        return self.versions[self.latest]


@pytest.fixture
def dataset_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _DatasetService:
    service = _DatasetService(tmp_path)
    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(Dataset=service))
    return service


def test_get_pins_exact_nested_reference_and_makes_an_independent_copy(
    dataset_service: _DatasetService, tmp_path: Path
) -> None:
    from cveta2.adapters.files.managed import read_snapshot
    from cveta2.adapters.files.managed_checkout import expected_parent

    def newer_version_arrived(_file: str) -> None:
        dataset_service.latest = "new"

    version = dataset_service.versions["old"]
    version.on_download = newer_version_arrived
    original = {name: (version.cache / name).read_bytes() for name in _FILES}
    target = tmp_path / "checkout"
    target.mkdir()
    downloaded = ManagedDataset.get(_REFERENCE, output=target)
    sibling = ManagedDataset.get(version_id="old", output=tmp_path / "sibling")

    assert downloaded.directory == target
    assert downloaded.verify().ready
    assert target.joinpath(".cveta2", "checkout.yaml").is_file()
    assert expected_parent(target, read_snapshot(target)) == "old"
    calls = dataset_service.events
    assert calls[0][1] == {
        "dataset_project": _PROJECT,
        "only_completed": True,
        "recursive_project_search": False,
        "include_archived": False,
    }
    assert sum(kind == "list" for kind, _criteria in calls) == 1
    get_ids = [criteria.get("dataset_id") for kind, criteria in calls if kind == "get" and isinstance(criteria, dict)]
    assert get_ids.count("old") >= 2
    assert "new" not in get_ids
    for filename, content in original.items():
        checkout_file = target / filename
        assert not checkout_file.is_symlink()
        assert checkout_file.stat().st_mode & stat.S_IWUSR
        assert checkout_file.read_bytes() == content
        checkout_file.write_bytes(b"edited")
        assert (version.cache / filename).read_bytes() == content
        assert (sibling.directory / filename).read_bytes() == content


def test_cli_get_by_exact_id_prints_progress_on_stdout(
    dataset_service: _DatasetService, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "old-checkout"
    main(["dataset", "get", "--from-version", "old", "--output", str(target)])

    assert dataset_service.events[0] == ("get", {"dataset_id": "old"})
    output = capsys.readouterr()
    assert "\r" not in output.out
    assert "Копирование файлов ClearML old" in output.out
    assert " · finished" in output.out
    assert str(target) in output.out
    assert ManagedDataset.open(target).verify().ready


@pytest.mark.parametrize("interrupted", [False, True])
def test_get_leaves_empty_destination_intact_after_download_failure(
    dataset_service: _DatasetService, tmp_path: Path, *, interrupted: bool
) -> None:
    def fail_nested_download(filename: str) -> None:
        if filename == _NESTED:
            if interrupted:
                raise KeyboardInterrupt
            raise OSError("read failed")

    dataset_service.versions["old"].on_download = fail_nested_download
    target = tmp_path / "existing-empty"
    target.mkdir()

    exception = KeyboardInterrupt if interrupted else Cveta2Error
    with pytest.raises(exception, match=None if interrupted else "task_42"):
        ManagedDataset.get(_REFERENCE, output=target)

    assert list(target.iterdir()) == []
    assert set(tmp_path.iterdir()) == {target, *(version.cache for version in dataset_service.versions.values())}


def test_get_preserves_nonempty_destination_without_downloading(
    dataset_service: _DatasetService, tmp_path: Path
) -> None:
    target = tmp_path / "occupied"
    target.mkdir()
    existing = target / "notes.txt"
    existing.write_bytes(b"keep")
    downloaded: list[str] = []
    dataset_service.versions["old"].on_download = downloaded.append

    with pytest.raises(Cveta2Error, match="occupied"):
        ManagedDataset.get(_REFERENCE, output=target)

    assert downloaded == []
    assert existing.read_bytes() == b"keep"


@pytest.mark.parametrize("reference", ["", "defects", "/defects", "Quality//defects", "Quality/../defects", "Quality/"])
def test_get_rejects_bad_reference_before_remote_lookup(reference: str, dataset_service: _DatasetService) -> None:
    with pytest.raises(Cveta2Error, match="PROJECT"):
        ManagedDataset.get(reference)
    assert dataset_service.events == []


def test_get_reports_elapsed_wait_before_a_nested_archive_download_finishes(
    dataset_service: _DatasetService, tmp_path: Path
) -> None:
    waiting = threading.Event()

    def observe(event: "ProgressEvent") -> None:
        if _NESTED in event.stage and event.status == "waiting" and event.elapsed > 0:
            waiting.set()

    def hold_nested_file(filename: str) -> None:
        if filename == _NESTED:
            assert waiting.wait(3)

    dataset_service.versions["old"].on_download = hold_nested_file
    with ManagedDataset.observe_progress(observe, interval=0.01):
        assert ManagedDataset.get(_REFERENCE, output=tmp_path / "checkout").directory.is_dir()


def test_get_writes_the_published_snapshot_tasks_and_classes_byte_for_byte(
    dataset_service: _DatasetService, tmp_path: Path
) -> None:
    cache = dataset_service.versions["old"].cache
    published = {name: (cache / name).read_bytes() for name in ("snapshot.yaml", "tasks.csv", "classes.yaml")}
    target = tmp_path / "checkout"

    ManagedDataset.get(_REFERENCE, output=target)

    assert {name: (target / name).read_bytes() for name in published} == published
    assert [entry["api"] for entry in load_classes(target)] == [_CLASS]


@pytest.mark.parametrize("missing", ROOT_FILES)
def test_get_refuses_a_version_without_a_root_file(
    dataset_service: _DatasetService, tmp_path: Path, missing: str
) -> None:
    version = dataset_service.versions["old"]
    version.files = tuple(name for name in _FILES if name != missing)
    downloaded: list[str] = []
    version.on_download = downloaded.append
    target = tmp_path / "checkout"

    with pytest.raises(Cveta2Error, match=re.escape(missing)):
        ManagedDataset.get(_REFERENCE, output=target)

    assert downloaded == []
    assert not target.exists()
    assert set(tmp_path.iterdir()) == {cached.cache for cached in dataset_service.versions.values()}


def test_get_names_the_retired_layout_of_an_earlier_version(dataset_service: _DatasetService, tmp_path: Path) -> None:
    version = dataset_service.versions["old"]
    version.files = ("dataset.yaml", "tasks.yaml", "dataset.csv", *_ARCHIVES)
    downloaded: list[str] = []
    version.on_download = downloaded.append
    target = tmp_path / "checkout"

    with pytest.raises(Cveta2Error, match=r"retired tasks\.yaml layout.*cveta2 dataset init"):
        ManagedDataset.get(_REFERENCE, output=target)

    assert downloaded == []
    assert not target.exists()


def test_get_does_not_call_a_standalone_bundle_version_a_retired_layout(
    dataset_service: _DatasetService, tmp_path: Path
) -> None:
    version = dataset_service.versions["old"]
    version.files = ("dataset.csv", "dataset.yaml", "tasks.yaml", "sources.tar.gz")
    target = tmp_path / "checkout"

    with pytest.raises(Cveta2Error) as refused:
        ManagedDataset.get(_REFERENCE, output=target)

    assert "missing managed payload files: snapshot.yaml, tasks.csv, classes.yaml." in str(refused.value)
    assert "retired" not in str(refused.value)
    assert not target.exists()


def test_cli_get_on_a_terminal_shows_elapsed_time_while_the_last_file_download_is_held(
    dataset_service: _DatasetService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The checkout is read back after the download, so only the download stage is watched.
    terminal = hold_terminal(monkeypatch, f"ClearML old · {_NESTED}")

    def hold_nested_file(filename: str) -> None:
        if filename == _NESTED:
            assert terminal.updated.wait(3)

    dataset_service.versions["old"].on_download = hold_nested_file
    with ManagedDataset.observe_progress(interval=0.01):
        main(["dataset", "get", _REFERENCE, "--output", str(tmp_path / "checkout")])

    held = terminal.frames()
    total = len(_FILES)
    assert all(f"{total - 1}/{total}" in frame for frame in held)
    assert len(terminal.timers()) >= 2
    output = terminal.getvalue()
    assert f"· {total}/{total} · finished" in output
    assert output.endswith(f"{tmp_path / 'checkout'}\n")
