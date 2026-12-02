"""Publication preview through the public managed dataset handle."""

from __future__ import annotations

import json
import shlex
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import pytest
import yaml
from botocore.exceptions import NoCredentialsError
from PIL import Image
from pydantic import TypeAdapter

from cveta2 import CSV_COLUMNS, ManagedDataset
from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.clearml.bundle import ClearMLStore
from cveta2.adapters.files.managed_archives import PARTITION_ARCHIVES, write_extended_csv
from cveta2.domain.bundle.models import ApiClass, DatasetParent, UploadError
from cveta2.interfaces.cli import main

if TYPE_CHECKING:
    from cveta2.adapters.execution.progress import ProgressEvent
    from cveta2.domain.managed.publication import PublicationDraft, PublicationMedia


@pytest.fixture
def draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    return make_publication_draft(tmp_path, monkeypatch)


def make_publication_draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    directory = tmp_path / "draft edits"
    directory.mkdir()
    source = {"type": "s3-csv", "uri": "s3://bucket/annotations.csv"}
    definition = {
        "format": "cveta2-managed",
        "schema_version": 1,
        "clearml": {"project": "Quality/Steel", "dataset": "defects", "output_uri": "s3://bucket/versions"},
        "api_url": "https://registry.example/classes",
        "sources": [source],
        "images": {"local_root": []},
    }
    candidates = []
    rows = []
    for split in ("train", "val"):
        image_path = tmp_path / f"{split}.jpg"
        Image.new("RGB", (40, 40)).save(image_path)
        candidates.append(
            {
                "image_name": image_path.name,
                "source_index": 0,
                "task_id": None,
                "outcome": "live",
                "digest": "a" * 64,
                "winner": True,
            }
        )
        rows.append(
            {
                "image_name": image_path.name,
                "image_width": 40,
                "image_height": 40,
                "image_path": str(image_path),
                "instance_shape": "box",
                "instance_label": "Кромка",
                "bbox_x_tl": -2,
                "bbox_y_tl": 3,
                "bbox_x_br": 20,
                "bbox_y_br": 20,
                "split": split,
            }
        )
    snapshot = {
        "format": "cveta2-managed-snapshot",
        "schema_version": 1,
        "observed_at": "2026-01-01T00:00:00Z",
        "expected_parent": None,
        "sources": [{**source, "etag": "v1"}],
        "candidates": candidates,
        "extended": {"raw": False, "save_tasks": False, "archives": list(PARTITION_ARCHIVES)},
    }
    (directory / "dataset.yaml").write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    (directory / "tasks.yaml").write_text(yaml.safe_dump(snapshot, allow_unicode=True), encoding="utf-8")
    pd.DataFrame(rows).to_csv(directory / "dataset.csv", index=False)
    for archive in PARTITION_ARCHIVES:
        write_extended_csv(directory, archive, pd.DataFrame(columns=CSV_COLUMNS))

    calls = []
    records = TypeAdapter(list[ApiClass]).validate_json(
        (Path(__file__).parents[1] / "fixtures" / "class-api-sample.json").read_bytes()
    )

    def fetch(_api: HttpClassApi, url: str) -> list[ApiClass]:
        calls.append(url)
        return records

    def latest(_store: ClearMLStore, _project: str, _name: str) -> DatasetParent | None:
        return None

    def reject_write(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Preview must perform zero ClearML writes")

    monkeypatch.setattr(HttpClassApi, "fetch", fetch)
    monkeypatch.setattr(ClearMLStore, "latest", latest)
    monkeypatch.setattr(ClearMLStore, "publish", reject_write)
    return directory, calls


def test_preview_checks_current_draft_and_freezes_every_registry_number(
    draft: tuple[Path, list[str]], tmp_path: Path
) -> None:
    directory, calls = draft
    original = (directory / "dataset.csv").read_bytes()

    result = ManagedDataset.open(directory).verify(for_publish=True, output=tmp_path / "review")

    assert result.ready, result.blockers
    assert calls == ["https://registry.example/classes"]
    assert result.autofixes == 2
    assert result.report_path.is_file()
    assert result.errors_csv.is_file()
    assert result.preview_directory is not None
    inventory = yaml.safe_load((result.preview_directory / "tasks.yaml").read_bytes())
    assert inventory["schema_version"] == 3
    expected = json.loads((Path(__file__).parents[1] / "fixtures" / "class-api-sample.json").read_bytes())
    assert inventory["classes"] == sorted(expected, key=lambda record: record["number"])
    assert "candidates" not in inventory
    preview = ManagedDataset.open(result.preview_directory)
    classes = preview.metadata.classes
    assert classes is not None
    assert classes["-1"].is_empty
    assert "302" not in classes
    assert classes["0"].name == "Кромка"
    assert not classes["0"].is_empty
    assert preview.verify().ready
    assert (directory / "dataset.csv").read_bytes() == original


def test_preview_replaces_earlier_attempt_and_lists_unassigned_splits(
    draft: tuple[Path, list[str]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory, calls = draft
    output = tmp_path / "review edits"
    csv_path = directory / "dataset.csv"
    original = csv_path.read_text(encoding="utf-8")
    csv_path.write_text(original.replace(",val\n", ",\n"), encoding="utf-8")
    cmd = ["dataset", "verify", str(directory), "--for-publish", "--output", str(output)]

    with pytest.raises(SystemExit):
        main(cmd)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Pending split for: val.jpg" in captured.err
    assert f"cveta2 dataset verify {shlex.quote(str(directory))}" in captured.err
    assert not (output / "preview").exists()
    declined = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert not declined["ready"]
    assert declined["changes"]["missing_split_images"] == ["val.jpg"]
    assert csv_path.read_text(encoding="utf-8") != original
    assert list(pd.read_csv(output / "errors.csv").columns) == list(CSV_COLUMNS)

    csv_path.write_text(original, encoding="utf-8")
    main(cmd)
    captured = capsys.readouterr()
    assert f"cveta2 dataset publish {shlex.quote(str(directory))}" in captured.err
    assert "s3://bucket/versions" in captured.err
    assert (output / "preview" / "dataset.csv").is_file()
    assert len(calls) == 2


def test_preview_refuses_explicit_empty_dictionary_and_replaces_ready_payload(
    draft: tuple[Path, list[str]], tmp_path: Path
) -> None:
    directory, calls = draft
    dataset = ManagedDataset.open(directory)
    output = tmp_path / "review"
    good = dataset.verify(for_publish=True, output=output)
    assert good.ready
    assert good.preview_directory is not None
    metadata = directory / "dataset.yaml"
    metadata.write_text(metadata.read_text(encoding="utf-8") + "classes: {}\n", encoding="utf-8")

    declined = dataset.verify(for_publish=True, output=output)

    assert not declined.ready
    assert not good.preview_directory.exists()
    assert any("classes does not match" in blocker for blocker in declined.blockers)
    assert len(calls) == 2


def test_preview_canonicalizes_parent_name_and_reports_deliberate_resplit(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft
    metadata = directory / "dataset.yaml"
    published_yaml = tmp_path / "parent.yaml"
    published_yaml.write_text(
        metadata.read_text(encoding="utf-8") + 'classes: {"0": {name: Старая кромка, is_empty: false}}\n',
        encoding="utf-8",
    )
    csv_path = directory / "dataset.csv"
    published_csv = tmp_path / "parent.csv"
    published_csv.write_bytes(csv_path.read_bytes())
    changed = pd.read_csv(csv_path)
    changed["instance_label"] = "Старая кромка"
    changed["split"] = ["val", "train"]
    changed.to_csv(csv_path, index=False)
    snapshot = directory / "tasks.yaml"
    original_snapshot = snapshot.read_text(encoding="utf-8")
    snapshot.write_text(original_snapshot.replace("expected_parent: null", "expected_parent: prior"), encoding="utf-8")

    def latest(_store: ClearMLStore, project: str, name: str) -> DatasetParent:
        return DatasetParent("prior", project, name, "1.0.0", published_yaml)

    def parent_file(_store: ClearMLStore, parent: DatasetParent, filename: str) -> Path:
        assert parent.dataset_id == "prior"
        assert filename == "dataset.csv"
        return published_csv

    monkeypatch.setattr(ClearMLStore, "latest", latest)
    monkeypatch.setattr(ClearMLStore, "parent_file", parent_file)
    dataset = ManagedDataset.open(directory)
    blocked = dataset.verify(for_publish=True)
    assert not blocked.ready
    assert blocked.changes.split_changes == (("train.jpg", "train", "val"), ("val.jpg", "val", "train"))

    accepted = dataset.verify(for_publish=True, force_resplit=True)

    assert accepted.ready, accepted.blockers
    assert accepted.preview_directory is not None
    assert accepted.expected_parent == "prior"
    assert accepted.autofixes == 4
    assert set(pd.read_csv(accepted.preview_directory / "dataset.csv")["instance_label"]) == {"Кромка"}


def test_registry_failure_keeps_report_with_no_preview(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft

    def bad_registry(_api: HttpClassApi, _url: str) -> list[ApiClass]:
        raise UploadError("Class API must return valid records")

    monkeypatch.setattr(HttpClassApi, "fetch", bad_registry)
    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.blockers == ("Class API must return valid records",)
    assert result.report_path.is_file()
    assert pd.read_csv(result.errors_csv).empty
    assert not result.ready


def test_missing_s3_credentials_keep_failed_review_diagnostics(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft
    csv = directory / "dataset.csv"
    rows = pd.read_csv(csv)
    rows["image_path"] = ""
    rows["s3_image_path"] = "s3://bucket/images/" + rows["image_name"]
    rows.to_csv(csv, index=False)

    def unavailable() -> None:
        raise NoCredentialsError

    monkeypatch.setattr("cveta2.adapters.s3.managed_media.make_s3_client", unavailable)
    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert not result.ready
    report = json.loads(result.report_path.read_bytes())
    assert any("NoCredentialsError" in issue["message"] for issue in report["issues"])
    assert result.errors_csv.is_file()


def test_verify_releases_registry_and_media_only_after_waiting_progress(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.composition import managed_publication

    directory, _ = draft
    registry = "Чтение реестра классов"
    media = "Проверка изображений"
    reached = {stage: threading.Event() for stage in (registry, media)}
    ticks = dict.fromkeys(reached, 0)
    fetch = HttpClassApi.fetch
    inspect = managed_publication._inspect_media

    def observe(event: ProgressEvent) -> None:
        if event.stage in ticks and event.status == "waiting" and event.elapsed > 0:
            ticks[event.stage] += 1
            if ticks[event.stage] == 2:
                reached[event.stage].set()

    def wait_on_registry(api: HttpClassApi, url: str) -> list[ApiClass]:
        assert reached[registry].wait(3)
        return fetch(api, url)

    def wait_on_media(path: Path, draft: PublicationDraft) -> PublicationMedia:
        assert reached[media].wait(3)
        return inspect(path, draft)

    monkeypatch.setattr(HttpClassApi, "fetch", wait_on_registry)
    monkeypatch.setattr(managed_publication, "_inspect_media", wait_on_media)
    with ManagedDataset.observe_progress(observe, interval=0.01):
        result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert all(count >= 2 for count in ticks.values())


def test_preview_resolves_publisher_cache_paths_through_current_project_mirrors(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.adapters.config.cache_locations import CacheLocations
    from cveta2.composition import managed_publication

    directory, _ = draft
    out = tmp_path / "other machine"
    historical = out / "images" / "steel" / "Prior project.123"
    folders = (tmp_path / "cache-b", tmp_path / "cache-a")
    mirrors = tuple(folder / "images" / "steel" / "Renewed project.123" for folder in folders)
    unrelated = folders[0] / "images" / "steel" / "Other project.789"
    for root in (*mirrors, unrelated):
        (root / "nested").mkdir(parents=True)
        for split in ("train", "val"):
            Image.new("RGB", (40, 40)).save(root / "nested" / f"{split}.jpg")
    csv_path = directory / "dataset.csv"
    rows = pd.read_csv(csv_path)
    rows["image_path"] = [str(historical / "nested" / name) for name in rows["image_name"]]
    rows.to_csv(csv_path, index=False)
    metadata = directory / "dataset.yaml"
    definition = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    definition["images"]["local_root"] = [str(historical)]
    metadata.write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(managed_publication, "resolve_cache_locations", lambda: CacheLocations(folders, "steel"))

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.preview_directory is not None
    finalized = ManagedDataset.open(result.preview_directory).metadata
    assert finalized.images.local_root == [str(path) for path in mirrors]
    copies = pd.read_csv(result.preview_directory / "dataset.csv")
    assert copies["image_path"].tolist() == [str(mirrors[0] / "nested" / name) for name in rows["image_name"]]


def test_changed_source_order_requires_a_new_fetch_before_preview(draft: tuple[Path, list[str]]) -> None:
    directory, calls = draft
    extra = {"type": "s3-csv", "uri": "s3://bucket/second.csv"}
    metadata = directory / "dataset.yaml"
    definition = yaml.safe_load(metadata.read_bytes())
    definition["sources"].insert(0, extra)
    metadata.write_text(yaml.safe_dump(definition), encoding="utf-8")
    history = directory / "tasks.yaml"
    snapshot = yaml.safe_load(history.read_bytes())
    snapshot["sources"].append(extra)
    history.write_text(yaml.safe_dump(snapshot), encoding="utf-8")

    result = ManagedDataset.open(directory).verify(for_publish=True)
    assert not result.ready
    assert "dataset update --from-dir" in " ".join(result.blockers)
    assert not calls


def test_publication_preview_reports_registry_rename_since_draft(draft: tuple[Path, list[str]]) -> None:
    directory, _ = draft
    dataset = ManagedDataset.open(directory)
    first = dataset.verify(for_publish=True)
    assert first.preview_directory is not None
    snapshot = yaml.safe_load((first.preview_directory / "tasks.yaml").read_bytes())
    record = next(entry for entry in snapshot["classes"] if entry["number"] == -1)
    name = record["name"]
    record["name"] = "Earlier name"
    (directory / "tasks.yaml").write_text(yaml.safe_dump(snapshot, allow_unicode=True))

    refreshed = dataset.verify(for_publish=True)

    assert refreshed.ready
    assert refreshed.preview_directory is not None
    report = json.loads(refreshed.report_path.read_bytes())
    assert report["changes"]["registry_changes"] == [f"#-1 name: 'Earlier name' → {name!r}"]
    published = yaml.safe_load((refreshed.preview_directory / "tasks.yaml").read_bytes())
    assert next(entry["name"] for entry in published["classes"] if entry["number"] == -1) == name
