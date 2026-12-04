"""Publication preview through the public managed dataset handle."""

from __future__ import annotations

import io
import json
import shlex
import tarfile
import threading
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, override

import pandas as pd
import pytest
import yaml
from botocore.exceptions import ClientError, NoCredentialsError
from PIL import Image

from cveta2 import CSV_COLUMNS, ManagedDataset
from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.clearml.bundle import ClearMLStore
from cveta2.adapters.files.managed_archives import PARTITION_ARCHIVES, archive_member_name, write_extended_csv
from cveta2.domain.bundle.models import ApiClass, DatasetParent, UploadError
from cveta2.domain.models import ProjectInfo
from cveta2.domain.storage import CloudStorageInfo
from cveta2.interfaces.cli import main
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.fixtures.fake_cvat_project import LoadedFixtures
from tests.fixtures.fake_s3 import FakeS3Client
from tests.helpers import write_split_config_yaml
from tests.managed.layout import load_classes, load_fetch, save_classes, save_entries, save_fetch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

    from cveta2.adapters.execution.progress import ProgressEvent
    from cveta2.application.ports.cache_folders import CacheFolders
    from cveta2.domain.managed.publication import (
        MediaLookup,
        PublicationDraft,
        PublicationImageCache,
        PublicationMedia,
    )


@pytest.fixture
def draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    return make_publication_draft(tmp_path, monkeypatch)


def make_publication_draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    directory = tmp_path / "draft edits"
    directory.mkdir()
    source = {"type": "s3-csv", "uri": "s3://bucket/annotations.csv"}
    project = {"type": "cvat-project", "project_id": 123}
    observed_project = {
        **project,
        "host": "https://cvat.example",
        "organization": "steel",
        "ignored_task_ids": [],
        "tasks": [],
    }
    cache = tmp_path / "shared" / "images" / "steel" / "Steel.123"
    cache.mkdir(parents=True)
    write_split_config_yaml(
        tmp_path / "config.yaml",
        project_ids={"steel": 123},
        cvat={"host": "https://cvat.example", "organization": "steel", "username": "test", "password": "test"},
        global_sections={"cache_folders": [str(tmp_path / "shared")]},
    )
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}))
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    definition = {
        "format": "cveta2-managed",
        "schema_version": 2,
        "clearml": {"project": "Quality/Steel", "dataset": "defects", "output_uri": "s3://bucket/versions"},
        "api_url": "https://registry.example/classes",
        "sources": [source, project],
        "images": {"local_root": []},
    }
    rows = []
    for split in ("train", "val"):
        image_path = cache / f"{split}.jpg"
        Image.new("RGB", (40, 40)).save(image_path)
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
        "schema_version": 4,
        "observed_at": "2026-01-01T00:00:00Z",
        "expected_parent": None,
        "sources": [{**source, "etag": "v1"}, observed_project],
        "extended": {"raw": False, "save_tasks": False, "archives": list(PARTITION_ARCHIVES)},
    }
    (directory / "dataset.yaml").write_text(yaml.safe_dump(definition, allow_unicode=True), encoding="utf-8")
    save_fetch(directory, snapshot)
    registry = (Path(__file__).parents[1] / "fixtures" / "class-api-sample.json").read_bytes()
    # The reviewer expects a box of Кромка only; every other class is intentionally absent.
    save_classes(
        directory, json.loads(registry), empty=[record["number"] for record in json.loads(registry) if record["number"]]
    )
    pd.DataFrame(rows).to_csv(directory / "dataset.csv", index=False)
    for archive in PARTITION_ARCHIVES:
        write_extended_csv(directory, archive, pd.DataFrame(columns=CSV_COLUMNS))

    calls: list[str] = []

    def fetch(_api: HttpClassApi, url: str) -> list[ApiClass]:
        calls.append(url)
        pytest.fail("Publication must use the saved classes.yaml and never read the class API")

    def latest(_store: ClearMLStore, _project: str, _name: str) -> DatasetParent | None:
        return None

    def reject_write(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Preview must perform zero ClearML writes")

    monkeypatch.setattr(HttpClassApi, "fetch", fetch)
    monkeypatch.setattr(ClearMLStore, "latest", latest)
    monkeypatch.setattr(ClearMLStore, "publish", reject_write)
    return directory, calls


def test_preview_checks_current_draft_and_stages_the_reviewed_classes(
    draft: tuple[Path, list[str]], tmp_path: Path
) -> None:
    directory, calls = draft
    original = (directory / "dataset.csv").read_bytes()

    result = ManagedDataset.open(directory).verify(for_publish=True, output=tmp_path / "review")

    assert result.ready, result.blockers
    assert calls == []
    assert result.autofixes == 2
    assert result.report_path.is_file()
    assert result.errors_csv.is_file()
    assert result.preview_directory is not None
    for name in ("snapshot.yaml", "tasks.csv", "classes.yaml"):
        assert (result.preview_directory / name).read_bytes() == (directory / name).read_bytes()
    assert "classes" not in yaml.safe_load((result.preview_directory / "dataset.yaml").read_bytes())
    assert ManagedDataset.open(result.preview_directory).verify().ready
    assert (directory / "dataset.csv").read_bytes() == original


def test_publication_accepts_readable_jpeg_header_without_pixels(draft: tuple[Path, list[str]]) -> None:
    directory, _ = draft
    rows = pd.read_csv(directory / "dataset.csv")
    train_image = Path(str(rows.loc[0, "image_path"]))
    jpeg = train_image.read_bytes()
    scan = jpeg.index(b"\xff\xda")
    scan_header_length = int.from_bytes(jpeg[scan + 2 : scan + 4])
    train_image.write_bytes(jpeg[: scan + 2 + scan_header_length])

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.autofixes == 2
    assert result.changes.quarantined_images == ()


def _add_cvat_source(directory: Path, project_id: int) -> None:
    project = {"type": "cvat-project", "project_id": project_id}
    metadata = directory / "dataset.yaml"
    definition = yaml.safe_load(metadata.read_bytes())
    definition["sources"].append(project)
    metadata.write_text(yaml.safe_dump(definition))
    snapshot = load_fetch(directory)
    snapshot["sources"].append({**snapshot["sources"][1], **project})
    save_fetch(directory, snapshot)


def test_publication_syncs_full_cvat_root_only_while_an_image_is_missing(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft
    csv = directory / "dataset.csv"
    rows = pd.read_csv(csv)
    kept, missing = (Path(value) for value in rows["image_path"])
    jpeg = missing.read_bytes()
    missing.unlink()
    rows["image_path"] = [str(kept), ""]
    rows["s3_image_path"] = ["", "s3://mirror/full/nested/val.jpg"]
    rows.to_csv(csv, index=False)
    original = csv.read_bytes()
    _add_cvat_source(directory, 456)

    config = tmp_path / "config-projects.yaml"
    settings = yaml.safe_load(config.read_bytes())
    settings["projects"]["steel"].update(sync_root="s3://mirror/full", ignored_prefix="untouched")
    settings["projects"]["other"] = {"id": 456, "sync_root": "extra"}
    config.write_text(yaml.safe_dump(settings))
    cloud = CloudStorageInfo(id=1, bucket="bucket", prefix="native", endpoint_url="https://s3.example")
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}), cloud_storage=cloud)
    cvat.other_projects = [ProjectInfo(id=456, name="Other")]
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    val_key = "mirror/full/nested/val.jpg"
    s3 = FakeS3Client({val_key: jpeg, "mirror/full/unreferenced": b"cache me", "bucket/extra/asset": b"extra"})

    def s3_client(endpoint: str) -> FakeS3Client:
        assert endpoint == "https://s3.example"
        return s3

    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", s3_client)
    dataset = ManagedDataset.open(directory)
    calls_at_inspection: list[str] = []

    def observe(event: ProgressEvent) -> None:
        if event.stage == "Проверка изображений" and event.status == "started":
            calls_at_inspection.extend(s3.get_calls)

    with ManagedDataset.observe_progress(observe):
        cold = dataset.verify(for_publish=True)

    assert cold.ready, cold.blockers
    assert [(call["Bucket"], call["Prefix"]) for call in s3.list_requests] == [
        ("mirror", "full/"),
        ("bucket", "extra/"),
    ]
    assert set(s3.get_calls) == {val_key, "mirror/full/unreferenced", "bucket/extra/asset"}
    assert calls_at_inspection == s3.get_calls
    assert (missing.parent / "full" / "unreferenced").read_bytes() == b"cache me"
    assert cold.preview_directory is not None
    val_path = missing.parent / "full" / "nested" / "val.jpg"
    assert pd.read_csv(cold.preview_directory / "dataset.csv").loc[1, "image_path"] == str(val_path)
    assert ManagedDataset.open(cold.preview_directory).metadata.images.local_root == [str(missing.parent)]
    s3.get_calls.clear()
    s3.list_requests.clear()
    s3.objects[val_key] = b"new remote bytes"

    warm = dataset.verify(for_publish=True)

    assert warm.ready, warm.blockers
    assert s3.list_requests == []
    assert s3.get_calls == []
    assert val_path.read_bytes() == jpeg
    assert csv.read_bytes() == original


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
    assert captured.out
    assert "Pending split for: val.jpg" in captured.out
    assert f"cveta2 dataset verify {shlex.quote(str(directory))}" in captured.out
    assert not (output / "preview").exists()
    declined = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert not declined["ready"]
    assert declined["changes"]["missing_split_images"] == ["val.jpg"]
    assert csv_path.read_text(encoding="utf-8") != original
    assert list(pd.read_csv(output / "errors.csv").columns) == list(CSV_COLUMNS)

    csv_path.write_text(original, encoding="utf-8")
    main(cmd)
    captured = capsys.readouterr()
    assert f"cveta2 dataset publish {shlex.quote(str(directory))}" in captured.out
    assert "s3://bucket/versions" in captured.out
    assert (output / "preview" / "dataset.csv").is_file()
    assert calls == []


def test_preview_refuses_a_frozen_classes_block_and_replaces_ready_payload(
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
    assert any("remove the classes block" in blocker for blocker in declined.blockers)
    assert calls == []


def test_preview_canonicalizes_a_saved_old_name_and_reports_deliberate_resplit(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory, _ = draft
    metadata = directory / "dataset.yaml"
    published_yaml = tmp_path / "parent.yaml"
    published_yaml.write_bytes(metadata.read_bytes())
    classes = load_classes(directory)
    next(entry for entry in classes if entry["api"]["number"] == 0)["old_names"] = ["Старая кромка"]
    (directory / "classes.yaml").write_text(yaml.safe_dump({"classes": classes}, allow_unicode=True), encoding="utf-8")
    csv_path = directory / "dataset.csv"
    published_csv = tmp_path / "parent.csv"
    published_csv.write_bytes(csv_path.read_bytes())
    changed = pd.read_csv(csv_path)
    changed["instance_label"] = "Старая кромка"
    changed["split"] = ["val", "train"]
    changed.to_csv(csv_path, index=False)
    snapshot = load_fetch(directory)
    snapshot["expected_parent"] = "prior"
    save_fetch(directory, snapshot)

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

    with pytest.raises(SystemExit):
        main(["dataset", "verify", str(directory), "--for-publish"])
    assert "Published splits changed | 2 изображений" in capsys.readouterr().out

    accepted = dataset.verify(for_publish=True, force_resplit=True)

    assert accepted.ready, accepted.blockers
    assert accepted.preview_directory is not None
    assert accepted.expected_parent == "prior"
    assert accepted.autofixes == 4
    assert set(pd.read_csv(accepted.preview_directory / "dataset.csv")["instance_label"]) == {"Кромка"}


def test_class_api_outage_has_no_effect_on_publication(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft

    def bad_registry(_api: HttpClassApi, _url: str) -> list[ApiClass]:
        raise UploadError("Class API must return valid records")

    monkeypatch.setattr(HttpClassApi, "fetch", bad_registry)
    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.preview_directory is not None


@pytest.mark.parametrize("failed_operation", ["listing", "transfer", "project lookup"])
def test_cache_failures_warn_and_keep_available_publication_images(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], failed_operation: str
) -> None:
    directory, _ = draft
    project_id = 456 if failed_operation == "project lookup" else 123
    cloud = CloudStorageInfo(id=1, bucket="bucket", prefix="images", endpoint_url="https://s3.example")
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=project_id, name="Steel"), [], [], {}), cloud_storage=cloud)
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))

    class FailedS3(FakeS3Client):
        @override
        def list_objects_v2(self, **kwargs: str) -> dict[str, Any]:
            if failed_operation == "listing":
                raise NoCredentialsError
            return super().list_objects_v2(**kwargs)

        @override
        def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": f"{Bucket}/{Key}"}}, "GetObject")

    s3 = FailedS3({"bucket/images/uncached.jpg": b"unavailable"})
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _: s3)
    if failed_operation != "project lookup":  # a missing image makes the check reach the sync
        csv = directory / "dataset.csv"
        rows = pd.read_csv(csv)
        uncached = rows.iloc[0].to_dict() | {
            "image_name": "uncached.jpg",
            "image_path": "",
            "s3_image_path": "s3://bucket/images/uncached.jpg",
        }
        pd.concat([rows, pd.DataFrame([uncached])], ignore_index=True).to_csv(csv, index=False)
    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert any("Проект CVAT 123" in line and "синхронизация кэша" in line for line in capture_logs)


@pytest.mark.parametrize("missing", ["CVAT project", "cache_folders"])
def test_publication_requires_declared_projects_and_shared_cache(
    draft: tuple[Path, list[str]], tmp_path: Path, missing: str
) -> None:
    directory, _ = draft
    if missing == "CVAT project":
        metadata = directory / "dataset.yaml"
        definition = yaml.safe_load(metadata.read_bytes())
        definition["sources"].pop()
        metadata.write_text(yaml.safe_dump(definition))
        snapshot = load_fetch(directory)
        snapshot["sources"].pop()
        save_fetch(directory, snapshot)
    else:
        config = tmp_path / "config-projects.yaml"
        data = yaml.safe_load(config.read_bytes())
        del data["cache_folders"]
        config.write_text(yaml.safe_dump(data))

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert not result.ready
    assert any(missing in blocker for blocker in result.blockers)
    assert result.report_path.is_file()
    assert result.errors_csv.is_file()


def test_publication_quarantines_images_with_unresolvable_cache_references(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft
    csv = directory / "dataset.csv"
    rows = pd.read_csv(csv)
    base = rows.iloc[0].to_dict() | {"split": "test"}
    project_cache = Path(base["image_path"]).parent
    outside = tmp_path / "outside.jpg"
    Image.new("RGB", (40, 40)).save(outside)
    sibling = project_cache / "images-other" / "wrong.jpg"
    sibling.parent.mkdir()
    Image.new("RGB", (40, 40)).save(sibling)
    Image.new("RGB", (40, 40)).save(project_cache / "reformatted.jpg")
    corrupt = project_cache / "corrupt.jpg"
    corrupt.write_bytes(b"not an image")
    additions = [
        base | {"image_name": "outside.jpg", "image_path": str(outside)},
        base | {"image_name": "wrong.jpg", "image_path": "", "s3_image_path": "s3://bucket/images-other/wrong.jpg"},
        base
        | {"image_name": "reformatted.jpg", "image_path": "", "s3_image_path": "s3://bucket/images/re\nformatted.jpg"},
        base | {"image_name": "corrupt.jpg", "image_path": str(corrupt)},
    ]
    pd.concat([rows, pd.DataFrame(additions)], ignore_index=True).to_csv(csv, index=False)
    cloud = CloudStorageInfo(id=1, bucket="bucket", prefix="images", endpoint_url="https://s3.example")
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}), cloud_storage=cloud)
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    s3 = FakeS3Client({"bucket/images-other/wrong.jpg": sibling.read_bytes()})
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _: s3)

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.changes.quarantined_images == ("corrupt.jpg", "outside.jpg", "reformatted.jpg", "wrong.jpg")
    assert s3.get_calls == []


def test_publication_reports_same_key_on_different_endpoints_as_ambiguous(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft
    _add_cvat_source(directory, 456)
    csv = directory / "dataset.csv"
    rows = pd.read_csv(csv)
    base = rows.iloc[0].to_dict()
    steel = Path(base["image_path"]).parent
    other = steel.with_name("Other.456")
    other.mkdir()
    for root in (steel, other):
        Image.new("RGB", (40, 40)).save(root / "duplicate.jpg")
    added = [
        base | {"image_name": name, "image_path": "", "split": "test", "s3_image_path": f"s3://bucket/images/{name}"}
        for name in ("duplicate.jpg", "uncached.jpg")  # the uncached image makes the check reach the sync
    ]
    pd.concat([rows, pd.DataFrame(added)], ignore_index=True).to_csv(csv, index=False)
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}))
    cvat.other_projects = [ProjectInfo(id=456, name="Other")]

    def storage(project_id: int) -> CloudStorageInfo:
        return CloudStorageInfo(
            id=project_id, bucket="bucket", prefix="images", endpoint_url=f"https://s3-{project_id}.example"
        )

    monkeypatch.setattr(cvat, "get_project_cloud_storage", storage)
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    s3 = FakeS3Client()
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _: s3)

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert len(s3.list_requests) == 2
    assert result.changes.quarantined_images == ("duplicate.jpg", "uncached.jpg")
    report = json.loads(result.report_path.read_bytes())
    assert any(issue["code"] == "media_ambiguous" for issue in report["issues"])


@pytest.mark.parametrize("listed_requested_key", [False, True])
def test_publication_does_not_confuse_s3_keys_with_the_same_cache_destination(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, listed_requested_key: bool
) -> None:
    directory, _ = draft
    csv = directory / "dataset.csv"
    rows = pd.read_csv(csv)
    base = rows.iloc[0].to_dict()
    image = Path(base["image_path"])
    cache_path = image.parent / "full" / "duplicate.jpg"
    cache_path.parent.mkdir()
    cache_path.write_bytes(image.read_bytes())
    duplicate = base | {
        "image_name": "duplicate.jpg",
        "image_path": "",
        "split": "test",
        "s3_image_path": "s3://bucket/full/duplicate.jpg",
    }
    pd.concat([rows, pd.DataFrame([duplicate])], ignore_index=True).to_csv(csv, index=False)
    config = tmp_path / "config-projects.yaml"
    settings = yaml.safe_load(config.read_bytes())
    settings["projects"]["steel"]["ignored_prefix"] = "full/alt"
    config.write_text(yaml.safe_dump(settings))
    cloud = CloudStorageInfo(id=1, bucket="bucket", prefix="full", endpoint_url="https://s3.example")
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}), cloud_storage=cloud)
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    s3 = FakeS3Client({"bucket/full/alt/full/duplicate.jpg": image.read_bytes()})
    if listed_requested_key:
        s3.objects["bucket/full/duplicate.jpg"] = image.read_bytes()
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _: s3)

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.changes.quarantined_images == ("duplicate.jpg",)


def test_verify_releases_cache_look_and_media_only_after_waiting_progress(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.adapters.files.managed_media import look_for_publication_media as search
    from cveta2.composition import managed_publication

    directory, _ = draft
    look = "Поиск изображений в кэше"
    media = "Проверка изображений"
    reached = {stage: threading.Event() for stage in (look, media)}
    ticks = dict.fromkeys(reached, 0)
    inspect = managed_publication._inspect_media

    def observe(event: ProgressEvent) -> None:
        if event.stage in ticks and event.status == "waiting" and event.elapsed > 0:
            ticks[event.stage] += 1
            if ticks[event.stage] == 2:
                reached[event.stage].set()

    def wait_on_look(
        path: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache], folders: CacheFolders
    ) -> MediaLookup:
        assert reached[look].wait(3)
        return search(path, draft, projects, folders)

    def wait_on_media(
        path: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache]
    ) -> PublicationMedia:
        assert reached[media].wait(3)
        return inspect(path, draft, projects)

    monkeypatch.setattr(managed_publication, "look_for_publication_media", wait_on_look)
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


def test_old_project_directory_does_not_shadow_exact_current_cache_path_or_key(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, _ = draft
    csv = directory / "dataset.csv"
    rows = pd.read_csv(csv)
    current = Path(str(rows.loc[0, "image_path"])).parent
    previous = current.with_name("Earlier name.123")
    previous.mkdir()
    for name in ("train.jpg", "val.jpg"):
        (previous / name).write_bytes(b"corrupt old copy")
    rows.loc[1, "image_path"] = ""
    rows.loc[1, "s3_image_path"] = "s3://bucket/images/val.jpg"
    rows.to_csv(csv, index=False)
    cloud = CloudStorageInfo(id=1, bucket="bucket", prefix="images", endpoint_url="https://s3.example")
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}), cloud_storage=cloud)
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _: FakeS3Client())

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.preview_directory is not None
    preview = pd.read_csv(result.preview_directory / "dataset.csv")
    assert preview["image_path"].tolist() == [str(current / "train.jpg"), str(current / "val.jpg")]


def test_publication_reads_real_paths_through_a_shared_cache_root_alias(
    draft: tuple[Path, list[str]], tmp_path: Path
) -> None:
    directory, _ = draft
    alias = tmp_path / "shared-alias"
    alias.symlink_to(tmp_path / "shared", target_is_directory=True)
    config = tmp_path / "config-projects.yaml"
    settings = yaml.safe_load(config.read_bytes())
    settings["cache_folders"] = [str(alias)]
    config.write_text(yaml.safe_dump(settings))

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert result.preview_directory is not None
    preview = pd.read_csv(result.preview_directory / "dataset.csv")
    assert preview["image_path"].tolist() == [
        str(alias / "images" / "steel" / "Steel.123" / name) for name in ("train.jpg", "val.jpg")
    ]


def test_publication_does_not_sync_project_id_from_a_different_cvat_server(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    directory, _ = draft
    history = load_fetch(directory)
    history["sources"][1]["host"] = "https://snapshot.example"
    save_fetch(directory, history)
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}))
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert cvat.call_counts["get_project"] == 0
    assert any("Проект CVAT 123" in line and "отличаются от снимка" in line for line in capture_logs)


def test_changed_source_order_requires_a_new_fetch_before_preview(draft: tuple[Path, list[str]]) -> None:
    directory, calls = draft
    extra = {"type": "s3-csv", "uri": "s3://bucket/second.csv"}
    metadata = directory / "dataset.yaml"
    definition = yaml.safe_load(metadata.read_bytes())
    definition["sources"].insert(0, extra)
    metadata.write_text(yaml.safe_dump(definition), encoding="utf-8")
    snapshot = load_fetch(directory)
    snapshot["sources"].append(extra)
    save_fetch(directory, snapshot)

    result = ManagedDataset.open(directory).verify(for_publish=True)
    assert not result.ready
    assert "dataset update --from-dir" in " ".join(result.blockers)
    assert not calls


def test_publication_uses_saved_records_after_the_live_registry_changed(draft: tuple[Path, list[str]]) -> None:
    directory, calls = draft
    reviewed = load_classes(directory)
    entry = next(entry for entry in reviewed if entry["api"]["number"] == -1)
    entry["api"]["name"] = "Earlier name"
    entry["old_names"] = ["Older"]
    (directory / "classes.yaml").write_text(yaml.safe_dump({"classes": reviewed}, allow_unicode=True), encoding="utf-8")
    draft_classes = (directory / "classes.yaml").read_bytes()

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert result.ready, result.blockers
    assert calls == []
    assert result.preview_directory is not None
    assert "registry_changes" not in json.loads(result.report_path.read_bytes())["changes"]
    assert (result.preview_directory / "classes.yaml").read_bytes() == draft_classes
    assert (directory / "classes.yaml").read_bytes() == draft_classes


@pytest.mark.parametrize("edited", ["classes.yaml", "snapshot.yaml"])
def test_preview_declines_generated_files_edited_after_the_draft_was_read(
    draft: tuple[Path, list[str]], monkeypatch: pytest.MonkeyPatch, edited: str
) -> None:
    from cveta2.composition import managed_publication

    directory, _ = draft
    inspect = managed_publication._inspect_media

    def edit_during_inspection(
        path: Path, draft: PublicationDraft, projects: Sequence[PublicationImageCache]
    ) -> PublicationMedia:
        if edited == "classes.yaml":
            entries = load_classes(directory)
            entries[0]["is_empty"] = not entries[0]["is_empty"]
            (directory / edited).write_text(yaml.safe_dump({"classes": entries}), encoding="utf-8")
        else:
            save_fetch(directory, {**load_fetch(directory), "observed_at": "2027-01-01T00:00:00Z"})
        return inspect(path, draft, projects)

    monkeypatch.setattr(managed_publication, "_inspect_media", edit_during_inspection)

    result = ManagedDataset.open(directory).verify(for_publish=True)

    assert not result.ready
    assert result.preview_directory is None
    assert result.blockers == (
        "The fetch snapshot or classes.yaml changed during preview. Run the verification again.",
    )


def test_cli_preview_logs_blocker_before_validation(
    draft: tuple[Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory, _ = draft
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (directory / "dataset.csv").unlink()

    with pytest.raises(SystemExit):
        main(["dataset", "verify", str(directory), "--for-publish"])

    output = capsys.readouterr().out
    assert "Публикация заблокирована" in output
    log = Path(output.splitlines()[-1].removeprefix("Журнал: "))
    diagnostics = log.read_text(encoding="utf-8")
    assert "required payload file is missing" in diagnostics
    assert "errors.csv" in diagnostics


def _corrupt_preview_archives(directory: Path) -> list[str]:
    definition_path = directory / "dataset.yaml"
    definition = yaml.safe_load(definition_path.read_bytes())
    snapshot = load_fetch(directory)
    for index in range(len(snapshot["sources"]), 4):
        source = {"type": "s3-csv", "uri": f"s3://bucket/{index}.csv"}
        definition["sources"].append(source)
        snapshot["sources"].append({**source, "etag": "v1"})
    archives = [*PARTITION_ARCHIVES, "extended/raw.csv.tar.gz"]
    archives.extend(f"extended/sources/source_{index}.csv.tar.gz" for index in range(4))
    snapshot["extended"].update(raw=True, archives=archives)
    definition_path.write_text(yaml.safe_dump(definition), encoding="utf-8")
    save_fetch(directory, snapshot)
    samples = (None, None, b"wrong_schema\n", b"a\n", b"a\x00", b"a\xff", b'a\n"bad', b"a,a\n")
    for index, (archive, content) in enumerate(zip(archives, samples, strict=True)):
        path = directory / archive
        path.parent.mkdir(exist_ok=True, parents=True)
        if content is None:
            path.write_bytes(b"not an archive")
            continue
        member = tarfile.TarInfo("wrong.csv" if index == 3 else archive_member_name(archive))
        member.size = len(content)
        with tarfile.open(path, "w:gz") as payload:
            payload.addfile(member, io.BytesIO(content))

    return archives


@pytest.mark.parametrize("corrupt_archives", [False, True])
def test_preview_cli_keeps_quarantine_and_all_archive_blockers(
    draft: tuple[Path, list[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    corrupt_archives: bool,
) -> None:
    directory, _ = draft
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    csv_path = directory / "dataset.csv"
    frame = pd.read_csv(csv_path)
    baseline: dict[str, object] = {str(key): value for key, value in frame.iloc[0].items()}
    failures = [
        dict(baseline, image_name="quarantined.jpg", bbox_x_br=-4),
        dict(baseline, image_name="unknown.jpg", instance_label="unknown label"),
        dict(baseline, image_name="deleted.jpg", instance_shape="deleted"),
        dict(baseline, image_name="missing.jpg", image_path=str(tmp_path / "missing.jpg")),
        dict(baseline, image_name="wrong-size.jpg", image_width=400),
        dict(baseline, image_name="wrong-bbox.jpg", bbox_x_tl=30, bbox_x_br=20),
    ]
    for failure in failures:
        image = tmp_path / str(failure["image_name"])
        if image.name != "missing.jpg":
            Image.new("RGB", (40, 40)).save(image)
        failure["image_path"] = str(image)
    pd.concat([frame, pd.DataFrame(failures)], ignore_index=True).to_csv(csv_path, index=False)
    archives = _corrupt_preview_archives(directory) if corrupt_archives else []

    review = tmp_path / "review"
    args = ["dataset", "verify", str(directory), "--for-publish", "--output", str(review)]
    if corrupt_archives:
        with pytest.raises(SystemExit):
            main(args)
    else:
        main(args)
    output = capsys.readouterr().out
    log = Path(output.splitlines()[-1].removeprefix("Журнал: ")).read_text(encoding="utf-8")
    result = json.loads((review / "report.json").read_bytes())
    assert result["ready"] is not corrupt_archives
    assert ("Публикация возможна" in output) is not corrupt_archives
    assert "quarantined.jpg" in log
    assert "bbox_x_tl" in log
    if corrupt_archives:
        assert len(result["blockers"]) == 8
        assert all(path in log for path in archives)
        table = [line for line in output.splitlines() if " | " in line][1:]
        assert "invalid tar.gz archive" in table[0]
        assert "| 2 архивов |" in table[0]
        assert len({line.split(" | ")[0] for line in table[:7]}) == 7
        assert all("архивов |" in line for line in table[:7])
        counts: dict[str, int] = {}
        for issue in result["issues"]:
            code = issue["code"]
            counts[code] = counts.get(code, 0) + 1
        ordered = sorted(counts, key=lambda code: (-counts[code], code))
        assert [line.split(" | ")[0] for line in table[7:12]] == ordered[:5]
        hidden = ordered[5:]
        assert hidden
        assert table[-1] == f"Другие причины ({len(hidden)}) | {sum(counts[code] for code in hidden)} замечаний | —"


def test_preview_cli_prioritizes_structural_causes(
    draft: tuple[Path, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    directory, _ = draft
    path = directory / "dataset.csv"
    pd.read_csv(path).drop(columns=["instance_label", "bbox_x_br"]).assign(extra="extra").to_csv(path, index=False)
    with pytest.raises(SystemExit):
        main(["dataset", "verify", str(directory), "--for-publish"])
    output = capsys.readouterr().out
    assert output.index("missing_column |") < output.index("No valid images remain for publication. |")


def test_preview_cli_lists_each_class_problem_once_as_a_blocking_cause(
    draft: tuple[Path, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    directory, _ = draft
    path = directory / "dataset.csv"
    frame = pd.read_csv(path)
    image = Path(frame.image_path[0]).with_name("extra.jpg")
    Image.new("RGB", (40, 40)).save(image)
    extra = frame.iloc[[0]].assign(image_name=image.name, image_path=str(image))
    forbidden = extra.assign(instance_label="Риски", bbox_x_tl=25, bbox_y_tl=25, bbox_x_br=35, bbox_y_br=35)
    pd.concat([frame, extra, forbidden], ignore_index=True).to_csv(path, index=False)
    entries = load_classes(directory)
    next(entry for entry in entries if entry["api"]["name"] == "Коррозия")["is_empty"] = False
    save_entries(directory, entries)

    with pytest.raises(SystemExit):
        main(["dataset", "verify", str(directory), "--for-publish"])

    output = capsys.readouterr().out
    table = [line for line in output.splitlines() if " | " in line][1:]
    causes = [line.split(" | ")[0] for line in table]
    assert causes[:2] == ["forbidden_class", "missing_class"]
    assert "| 1 изображений | The box belongs to class 2 'Риски'" in table[0]
    assert "| 1 замечаний | classes.yaml requires class 3 'Коррозия'" in table[1]
    assert not any("classes.yaml" in cause for cause in causes)
    assert "блокирующих условий — 2" in output
