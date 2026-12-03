"""``upload-dataset`` validates the bundle's current files and publishes them as they are."""

import json
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pandas as pd
import pytest
import yaml

from cveta2.adapters.clearml.bundle import S3Roots
from cveta2.application.ports.dataset_bundle import BundleServices
from cveta2.application.use_cases.dataset_bundle import prepare_dataset, upload_dataset
from cveta2.domain.bundle.models import ClassInfo, DatasetMetadata, DatasetParent, UploadError
from cveta2.domain.bundle.preparation import PUBLISHED_NAMES, PrepareOptions
from tests.bundle.conftest import API_URL, DATASET, PROJECT, Scenario, Storage, api_class


def _prepare(scenario: Scenario, tmp_path: Path, options: PrepareOptions | None = None) -> Path:
    source, default, services, _store, _classes = scenario
    prepared = tmp_path / "prepared"
    assert prepare_dataset(source, prepared, options or default, services).ready
    return prepared


def _edit_rows(prepared: Path, edit: Callable[[pd.DataFrame], pd.DataFrame]) -> None:
    path = prepared / "dataset.csv"
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    edit(frame).to_csv(path, index=False)


def _edit_metadata(prepared: Path, edit: Callable[[dict[str, object]], object]) -> None:
    path = prepared / "dataset.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _edit_report(prepared: Path, edit: Callable[[dict[str, object]], None]) -> None:
    path = prepared / "report.json"
    data = json.loads(path.read_bytes())
    edit(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def _set_split(name: str, split: str) -> Callable[[pd.DataFrame], pd.DataFrame]:
    def edit(frame: pd.DataFrame) -> pd.DataFrame:
        frame.loc[frame["image_name"] == name, "split"] = split
        return frame

    return edit


def _clearml(data: dict[str, object]) -> dict[str, str]:
    return cast("dict[str, str]", data["clearml"])


def _parent_metadata(path: Path) -> Path:
    metadata = DatasetMetadata(api_url=API_URL, classes={"cat": ClassInfo(prod_id=7)})
    path.write_text(yaml.safe_dump(metadata.model_dump(mode="json"), sort_keys=False), encoding="utf-8")
    return path


def test_upload_publishes_four_files_with_output_uri_and_writes_publication_json(
    scenario: Scenario, tmp_path: Path
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(prepared, lambda data: _clearml(data).update(output_uri="s3://bucket/.clearml"))
    expected = {name: (prepared / name).read_bytes() for name in ("dataset.csv", "dataset.yaml", "sources.tar.gz")}
    publication = upload_dataset(prepared, services)
    assert publication.dataset_id == "child"
    assert yaml.safe_load(store.published["dataset.yaml"])["schema_version"] == 1
    assert set(store.published) == set(PUBLISHED_NAMES)
    assert {name: store.published[name] for name in expected} == expected
    assert store.published["tasks.yaml"] == (prepared / "tasks.yaml").read_bytes()
    assert store.output_uri == "s3://bucket/.clearml"
    assert store.parent_id is None
    assert "s3://bucket" in cast("Storage", services.s3).checked
    record = json.loads((prepared / "publication.json").read_bytes())
    assert record["dataset_id"] == "child"
    assert record["version"] == "1.0.0"
    assert (record["project"], record["dataset"]) == (PROJECT, DATASET)
    assert record["published_at"]


def test_upload_accepts_edits_and_rederives_tasks(scenario: Scenario, tmp_path: Path) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    assert yaml.safe_load((prepared / "tasks.yaml").read_text())["included"] == [1, 2, 3]

    def edit(frame: pd.DataFrame) -> pd.DataFrame:
        frame = frame[frame["image_name"] != "val2.png"].copy()
        frame.loc[frame["image_name"] == "train.png", "bbox_x_br"] = "25"
        return frame

    _edit_rows(prepared, edit)
    upload_dataset(prepared, services)
    assert store.calls == 1
    assert yaml.safe_load((prepared / "tasks.yaml").read_text())["included"] == [1, 2]
    assert b"val2.png" not in store.published["dataset.csv"]
    assert store.published["tasks.yaml"] == (prepared / "tasks.yaml").read_bytes()


def _clear_splits(frame: pd.DataFrame) -> pd.DataFrame:
    frame["split"] = ""
    return frame


@pytest.mark.parametrize(
    ("edit", "count"), [(_set_split("val2.png", ""), 1), (_clear_splits, 3)], ids=["one-image", "every-image"]
)
def test_upload_refuses_rows_without_split_in_the_words_of_pending(
    scenario: Scenario, tmp_path: Path, edit: Callable[[pd.DataFrame], pd.DataFrame], count: int
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_rows(prepared, edit)
    with pytest.raises(UploadError) as caught:
        upload_dataset(prepared, services)
    assert str(caught.value) == (
        f"dataset.csv не готов к публикации:\n  заполните split у {count} изображений в {prepared / 'dataset.csv'}"
    )
    assert store.calls == 0


def _nameless_row_without_split(frame: pd.DataFrame) -> pd.DataFrame:
    row = frame.iloc[[0]].assign(image_name="", split="")
    return pd.concat([frame, row], ignore_index=True)


@pytest.mark.parametrize(
    "edit",
    [
        *(_set_split("val2.png", value) for value in (" ", "nan", "None", "<NA>", "TRAIN")),
        _nameless_row_without_split,
    ],
    ids=["blank", "nan", "None", "NA", "uppercase", "nameless-row"],
)
def test_upload_never_publishes_a_row_without_a_valid_split(
    scenario: Scenario, tmp_path: Path, edit: Callable[[pd.DataFrame], pd.DataFrame]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_rows(prepared, edit)
    with pytest.raises(UploadError):
        upload_dataset(prepared, services)
    assert store.calls == 0


def test_upload_refuses_an_untrainable_split_in_the_words_of_pending(scenario: Scenario, tmp_path: Path) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_rows(prepared, lambda frame: frame.assign(split="train"))
    with pytest.raises(UploadError) as caught:
        upload_dataset(prepared, services)
    assert str(caught.value) == "dataset.csv не готов к публикации:\n  в val нет изображений"
    assert store.calls == 0


def test_upload_refuses_missing_active_class_naming_both_fixes(scenario: Scenario, tmp_path: Path) -> None:
    _source, options, services, store, classes = scenario
    classes.records.append(api_class(8, "cup"))
    prepared = _prepare(scenario, tmp_path, options.model_copy(update={"class_empty": {8: True}}))

    def include_cup(empty: bool) -> Callable[[dict[str, object]], None]:  # noqa: FBT001
        def edit(data: dict[str, object]) -> None:
            cast("dict[str, object]", data["classes"])["cup"] = {"prod_id": 8, "empty": empty, "alt_names": []}

        return edit

    _edit_metadata(prepared, include_cup(empty=False))
    with pytest.raises(UploadError, match=r"cup(.|\n)*empty: true"):
        upload_dataset(prepared, services)
    assert store.calls == 0
    _edit_metadata(prepared, include_cup(empty=True))
    assert upload_dataset(prepared, services).dataset_id == "child"


def test_changed_split_of_published_image_is_refused_unless_forced(scenario: Scenario, tmp_path: Path) -> None:
    _source, _options, services, store, _classes = scenario
    store.parent = DatasetParent("parent-id", "inspection", "training", "1", _parent_metadata(tmp_path / "parent.yaml"))
    published = tmp_path / "parent.csv"
    published.write_text("image_name,split\nval.png,val\n", encoding="utf-8")
    store.parent_files["dataset.csv"] = published
    prepared = _prepare(scenario, tmp_path)
    _edit_rows(prepared, _set_split("val.png", "test"))
    with pytest.raises(UploadError, match=r"val\.png: val → test(.|\n)*--force-resplit"):
        upload_dataset(prepared, services)
    assert store.calls == 0
    assert upload_dataset(prepared, services, force_resplit=True).dataset_id == "child"
    assert store.parent_id == "parent-id"
    # An image the parent does not hold may have any split.
    _edit_rows(prepared, _set_split("val.png", "val"))
    _edit_rows(prepared, _set_split("val2.png", "test"))
    upload_dataset(prepared, services)
    assert store.calls == 2


def test_untraceable_rows_are_accepted_and_counted(
    scenario: Scenario, tmp_path: Path, capture_info_logs: list[str]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)

    def add_untraced(frame: pd.DataFrame) -> pd.DataFrame:
        row = frame[frame["image_name"] == "val2.png"].iloc[0].copy()
        row[["bbox_x_tl", "bbox_y_tl", "bbox_x_br", "bbox_y_br", "task_id"]] = ["22", "22", "30", "30", "99"]
        return pd.concat([frame, row.to_frame().T], ignore_index=True)

    _edit_rows(prepared, add_untraced)
    upload_dataset(prepared, services)
    assert store.calls == 1
    tasks = yaml.safe_load((prepared / "tasks.yaml").read_text())
    assert tasks["included"] == [1, 2, 3]
    assert 99 not in tasks["included"]
    assert any(line.startswith("1 строк dataset.csv") for line in capture_info_logs)


def test_missing_image_file_is_refused_naming_it(scenario: Scenario, tmp_path: Path) -> None:
    _source, options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    missing = Path(options.local_roots[0]) / "val.png"
    missing.unlink()
    with pytest.raises(UploadError, match=r"Нет файлов изображений(.|\n)*" + re.escape(str(missing))):
        upload_dataset(prepared, services)
    assert store.calls == 0


def test_missing_files_listing_is_capped(scenario: Scenario, tmp_path: Path) -> None:
    _source, options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    root = Path(options.local_roots[0])

    def add_missing(frame: pd.DataFrame) -> pd.DataFrame:
        rows = frame.iloc[[0] * 21].copy()
        rows["image_name"] = [f"gone-{index}.png" for index in range(21)]
        rows["image_path"] = [str(root / f"gone-{index}.png") for index in range(21)]
        return pd.concat([frame, rows], ignore_index=True)

    _edit_rows(prepared, add_missing)
    with pytest.raises(UploadError, match=r"\(21\)") as caught:
        upload_dataset(prepared, services)
    assert "gone-19.png" in str(caught.value)
    assert "gone-20.png" not in str(caught.value)
    assert "и ещё 1" in str(caught.value)
    assert store.calls == 0


def test_upload_dataset_passes_with_one_listed_root_unavailable(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(
        prepared,
        lambda data: cast("dict[str, list[str]]", data["images"])["local_root"].append("/nonexistent/root"),
    )
    upload_dataset(prepared, services)
    assert store.calls == 1
    assert len([m for m in capture_logs if "/nonexistent/root" in m]) == 1


def _move_first_row_under(root: str) -> Callable[[pd.DataFrame], pd.DataFrame]:
    """Edit ``dataset.csv`` so that the ``image_path`` of its first row lies under *root*."""

    def edit(frame: pd.DataFrame) -> pd.DataFrame:
        frame.loc[frame.index[0], "image_path"] = f"{root}/{frame.loc[frame.index[0], 'image_name']}"
        return frame

    return edit


def test_upload_dataset_stops_when_an_unavailable_listed_root_holds_a_row(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(
        prepared,
        lambda data: cast("dict[str, list[str]]", data["images"])["local_root"].append("/nonexistent/root"),
    )
    _edit_rows(prepared, _move_first_row_under("/nonexistent/root"))
    with pytest.raises(UploadError, match="Cannot use local root"):
        upload_dataset(prepared, services)
    assert store.calls == 0
    # The root is reported with its own error, never skipped as one that holds no row.
    assert [m for m in capture_logs if "корень пропущен" in m] == []


def test_verify_stops_on_a_row_under_an_unavailable_listed_root(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str]
) -> None:
    source, default, services, _store, _classes = scenario
    _edit_rows(source, _move_first_row_under("/nonexistent/root"))
    options = default.model_copy(update={"local_roots": (*default.local_roots, "/nonexistent/root")})
    # The image under the unavailable root is missing, and that check comes before the roots are looked at.
    with pytest.raises(UploadError, match="Нет файлов изображений"):
        prepare_dataset(source, tmp_path / "prepared", options, services)
    assert not (tmp_path / "prepared").exists()
    assert [m for m in capture_logs if "корень пропущен" in m] == []


def test_upload_refuses_rejected_or_repaired_rows(scenario: Scenario, tmp_path: Path) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_rows(prepared, lambda frame: pd.concat([frame, frame.iloc[[0]]], ignore_index=True))
    with pytest.raises(UploadError, match="не проходит проверку") as caught:
        upload_dataset(prepared, services)
    assert "строка " in str(caught.value)
    assert "Исправьте или удалите эти строки" in str(caught.value)
    assert store.calls == 0


def test_upload_refuses_an_api_url_with_a_slash_in_its_password(scenario: Scenario, tmp_path: Path) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(prepared, lambda data: data.update(api_url="https://key:se/cret@host/api"))
    with pytest.raises(UploadError, match=r"Invalid dataset metadata .*api_url must not contain credentials") as caught:
        upload_dataset(prepared, services)
    assert "se/cret" not in str(caught.value)
    assert store.calls == 0


@pytest.mark.parametrize("where", ["dataset.yaml", "registry"])
def test_upload_refuses_class_identity_mismatch(scenario: Scenario, tmp_path: Path, where: str) -> None:
    _source, _options, services, store, classes = scenario
    prepared = _prepare(scenario, tmp_path)
    if where == "dataset.yaml":
        _edit_metadata(
            prepared,
            lambda data: data.update(classes={"kitty": {"prod_id": 7, "empty": False, "alt_names": []}}),
        )
    else:
        classes.records = [api_class(7, "kitty")]
    with pytest.raises(UploadError, match="kitty"):
        upload_dataset(prepared, services)
    assert store.calls == 0


@pytest.mark.parametrize("metadata", ["copy", "absent"])
def test_newer_parent_after_verify_refuses(scenario: Scenario, tmp_path: Path, metadata: str) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    metadata_path = None
    if metadata == "copy":
        metadata_path = tmp_path / "parent.yaml"
        shutil.copyfile(prepared / "dataset.yaml", metadata_path)
    store.parent = DatasetParent("new", PROJECT, DATASET, "2", metadata_path)
    with pytest.raises(UploadError, match="verify"):
        upload_dataset(prepared, services)
    assert store.calls == 0


def _drop_record(prepared: Path) -> None:
    def edit(data: dict[str, object]) -> None:
        del data["parent"], data["destination"]

    _edit_report(prepared, edit)


@pytest.mark.parametrize(
    "damage",
    [
        _drop_record,
        lambda prepared: (prepared / "report.json").unlink(),
        lambda prepared: _edit_metadata(prepared, lambda data: _clearml(data).update(dataset="renamed")),
    ],
    ids=["no-record", "no-report", "changed-destination"],
)
def test_missing_record_or_changed_destination_warns_and_publishes(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str], damage: Callable[[Path], None]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    damage(prepared)
    upload_dataset(prepared, services)
    assert store.calls == 1
    assert any("verify" in message for message in capture_logs)


def test_parent_change_during_checks_refuses(
    scenario: Scenario, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    checks = 0

    def latest(_project: str, _name: str) -> DatasetParent | None:
        nonlocal checks
        checks += 1
        return None if checks == 1 else DatasetParent("new", "inspection", "training", "2", None)

    monkeypatch.setattr(store, "latest", latest)
    with pytest.raises(UploadError, match="изменился во время проверок"):
        upload_dataset(prepared, services)
    assert checks == 2
    assert store.calls == 0


def test_missing_clearml_destination_is_refused(scenario: Scenario, tmp_path: Path) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(prepared, lambda data: data.pop("clearml"))
    with pytest.raises(UploadError, match=r"clearml\.project"):
        upload_dataset(prepared, services)
    assert store.calls == 0


@pytest.mark.parametrize(
    "damage",
    [
        lambda path: path.write_bytes(b"not a gzip archive"),
        lambda path: path.unlink(),
    ],
    ids=["garbage", "deleted"],
)
def test_corrupt_or_missing_archive_is_refused(
    scenario: Scenario, tmp_path: Path, damage: Callable[[Path], None]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    damage(prepared / "sources.tar.gz")
    with pytest.raises(UploadError, match=r"sources\.tar\.gz"):
        upload_dataset(prepared, services)
    assert store.calls == 0


def test_unwritable_publication_record_only_warns(
    scenario: Scenario, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)

    def fail(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(services.files, "write_publication", fail)
    assert upload_dataset(prepared, services).dataset_id == "child"
    assert store.calls == 1
    assert any("publication.json" in message and "disk full" in message for message in capture_logs)


def test_second_upload_warns_about_earlier_publication(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    (prepared / "publication.json").write_text(json.dumps({"dataset_id": "earlier-id", "version": "1.0.0"}))
    upload_dataset(prepared, services)
    assert store.calls == 1
    assert any("earlier-id" in message for message in capture_logs)
    assert json.loads((prepared / "publication.json").read_bytes())["dataset_id"] == "child"


def test_repeated_upload_warns_about_the_publication_before_the_parent_refusal(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str]
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    upload_dataset(prepared, services)
    # The first publication is now the latest version, which verify did not see.
    store.parent = DatasetParent("child", PROJECT, DATASET, "1.0.0", _parent_metadata(tmp_path / "parent.yaml"))
    capture_logs.clear()
    with pytest.raises(UploadError, match="После verify появилась новая версия"):
        upload_dataset(prepared, services)
    assert store.calls == 1
    warning = (
        "Каталог уже опубликован (publication.json): датасет child, версия 1.0.0. "
        "Новая публикация создаст ещё одну версию."
    )
    assert [message for message in capture_logs if "Каталог уже опубликован" in message] == [warning]


@pytest.mark.parametrize("refused", ["roots", "output-bucket"])
def test_unlisted_s3_root_or_output_bucket_is_refused(scenario: Scenario, tmp_path: Path, refused: str) -> None:
    source, options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    storage = cast("Storage", services.s3)
    if refused == "roots":
        storage.fail = True
        with pytest.raises(UploadError, match="unavailable root"):
            prepare_dataset(source, tmp_path / "unavailable", options, services)
    else:
        _edit_metadata(prepared, lambda data: _clearml(data).update(output_uri="s3://output/.clearml"))
        storage.refused = {"s3://output"}
    with pytest.raises(UploadError, match="unavailable root"):
        upload_dataset(prepared, services)
    assert store.calls == 0


@pytest.mark.parametrize(
    ("listing", "refusal"),
    [
        ([], None),
        (None, "S3 listing unavailable for s3://output"),
        (PermissionError("NoSuchBucket"), "Cannot access S3 root s3://output"),
    ],
    ids=["empty-bucket", "no-listing", "missing-bucket"],
)
def test_output_bucket_must_exist_but_may_be_empty(
    scenario: Scenario,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listing: list[str] | Exception | None,
    refusal: str | None,
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(prepared, lambda data: _clearml(data).update(output_uri="s3://output/.clearml"))

    def list_objects(*, remote_url: str, return_full_path: bool) -> list[str] | None:
        assert return_full_path
        if remote_url == "s3://bucket/images/":
            return ["s3://bucket/images/train.png"]
        assert remote_url == "s3://output/"
        if isinstance(listing, Exception):
            raise listing
        return listing

    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(StorageManager=SimpleNamespace(list=list_objects)))
    real_storage = BundleServices(
        api=services.api,
        datasets=services.datasets,
        s3=S3Roots(),
        roots=services.roots,
        files=services.files,
        media=services.media,
    )
    if refusal is None:
        assert upload_dataset(prepared, real_storage).dataset_id == "child"
        assert store.output_uri == "s3://output/.clearml"
    else:
        with pytest.raises(UploadError, match=re.escape(refusal)):
            upload_dataset(prepared, real_storage)
        assert store.calls == 0


def test_upload_refuses_unversioned_preparation_and_retries_with_explicit_version(
    scenario: Scenario, tmp_path: Path
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(prepared, lambda data: data.pop("schema_version", None))
    with pytest.raises(UploadError, match="schema_version"):
        upload_dataset(prepared, services)
    assert store.calls == 0
    _edit_metadata(prepared, lambda data: data.update(schema_version=1))
    assert upload_dataset(prepared, services).dataset_id == "child"


def test_upload_checks_reserved_labels_in_the_edited_csv(scenario: Scenario, tmp_path: Path) -> None:
    _source, options, services, store, classes = scenario
    classes.records.append(api_class(8, "background"))
    prepared = _prepare(scenario, tmp_path, options.model_copy(update={"class_empty": {8: True}}))
    path = prepared / "dataset.yaml"
    metadata = yaml.safe_load(path.read_bytes())
    metadata["classes"]["background"]["empty"] = False
    path.write_text(yaml.safe_dump(metadata), encoding="utf-8")
    rows = pd.read_csv(prepared / "dataset.csv", dtype=str, keep_default_na=False)
    rows.loc[1, "instance_label"] = "background"
    rows.to_csv(prepared / "dataset.csv", index=False)
    with pytest.raises(UploadError, match="CSV row 3"):
        upload_dataset(prepared, services)
    assert store.calls == 0


@pytest.mark.parametrize("secret", ["https://reader:hunter2@host/images", "//reader:hunter2@host/images"])
def test_upload_refuses_a_url_shaped_local_root_naming_its_entry(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str], secret: str
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_metadata(prepared, lambda data: cast("dict[str, list[str]]", data["images"])["local_root"].append(secret))
    with pytest.raises(UploadError) as caught:
        upload_dataset(prepared, services)
    assert str(caught.value) == "Local root must be an absolute directory path, not a URL: images.local_root entry 2"
    assert store.calls == 0
    assert not any("hunter2" in message for message in capture_logs)


@pytest.mark.parametrize("secret", ["/mnt/https://reader:hunter2@host/a.png", "//reader:hunter2@host/a.png"])
def test_upload_names_an_absolute_url_shaped_image_path_by_row(
    scenario: Scenario, tmp_path: Path, capture_logs: list[str], secret: str
) -> None:
    _source, _options, services, store, _classes = scenario
    prepared = _prepare(scenario, tmp_path)
    _edit_rows(prepared, lambda frame: frame.assign(image_path=frame["image_path"].where(frame.index != 1, secret)))
    with pytest.raises(UploadError) as caught:
        upload_dataset(prepared, services)
    assert str(caught.value) == "Upload image_path must be an absolute local path: image_path, row 3"
    assert store.calls == 0
    assert not any("hunter2" in message for message in capture_logs)
