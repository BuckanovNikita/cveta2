"""Incremental updates preserve review decisions and transfer source ownership across inventory changes."""

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import pytest
import yaml

from cveta2 import ManagedDataset
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedSource
from cveta2.domain.managed.snapshot import ObservedObject, ObservedSource
from cveta2.interfaces.cli import main
from tests.managed.layout import ROOT_FILES, load_classes, load_fetch, save_fetch
from tests.managed.test_init import FIRST, SECOND, Sources, box, initialize, regular_job

if TYPE_CHECKING:
    from cveta2.adapters.execution.progress import ProgressEvent


def _counted(events: "list[ProgressEvent]") -> set[tuple[str, int, int | None]]:
    """Collect the totals of finished counted stages."""
    return {(e.stage, e.completed, e.total) for e in events if e.status == "finished" and e.total is not None}


def _drop_source_archives(directory: Path, **recorded: str) -> None:
    """Turn a draft into one written before source archives existed."""
    path = directory / "snapshot.yaml"
    snapshot = yaml.safe_load(path.read_bytes())
    for archive in list(snapshot["extended"]["archives"]):
        if archive.startswith("extended/sources/"):
            (directory / archive).unlink()
            snapshot["extended"]["archives"].remove(archive)
    path.write_text(yaml.safe_dump(snapshot | recorded))


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Sources:
    reader = Sources()
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    return reader


def test_source_unchanged_retains_removed_image_and_explicit_classes(
    live: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parent = initialize(tmp_path / "parent", raw=True, save_tasks=True)
    csv_path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(csv_path)
    reviewed = reviewed.loc[reviewed.image_name == "other.jpg"].assign(split="test", instance_label="ручная правка")
    reviewed.to_csv(csv_path, index=False)
    metadata = parent.directory / "dataset.yaml"
    metadata.write_text(metadata.read_text() + "classes: {}\n")
    live.reads.clear()
    output = tmp_path / "next"
    capsys.readouterr()
    main(["dataset", "update", "--from-dir", str(parent.directory), "--output", str(output)])
    assert live.reads == []
    unchanged = capsys.readouterr().out
    assert "Задачи проекта 7 без повторного чтения · 3/3 · finished" in unchanged
    assert "CSV без повторного чтения · 2/2 · finished" in unchanged
    assert "Чтение" not in unchanged
    assert unchanged.endswith(f"Родительская версия ClearML: нет\nОбновлённый черновик: {output}\n")
    result = pd.read_csv(output / "dataset.csv")
    assert result.instance_label.tolist() == ["ручная правка"]
    assert result.split.tolist() == ["test"]
    assert yaml.safe_load((output / "dataset.yaml").read_bytes())["classes"] == {}
    assert not (output / "extended/raw.csv.tar.gz").exists()
    assert not (output / "extended/.tasks").exists()
    live.tasks[9] = [box("new.jpg", "newer source", 9)]
    live.reads.clear()
    newer = tmp_path / "changed"
    main(["dataset", "update", "--from-dir", str(parent.directory), "--output", str(newer)])
    changed = capsys.readouterr().out
    assert "Чтение проекта 7 · 1/1 · finished" in changed
    assert "Задачи проекта 7 без повторного чтения · 3/3 · finished" in changed
    assert "CSV без повторного чтения · 2/2 · finished" in changed
    assert live.reads == [9]
    assert set(pd.read_csv(newer / "dataset.csv").image_name) == {"new.jpg", "other.jpg"}


def test_python_update_separates_read_tasks_from_tasks_kept_without_a_read(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = initialize(tmp_path / "parent")
    live.tasks[9] = [box("new.jpg", "newer source", 9)]
    live.objects[SECOND] = [box("other.jpg", "second revision")]
    unchanged = live.inspect

    def inspect(source: ManagedSource) -> ObservedSource:
        observed = unchanged(source)
        if isinstance(observed, ObservedObject) and observed.uri == SECOND:
            return observed.model_copy(update={"etag": "changed"})
        return observed

    monkeypatch.setattr(live, "inspect", inspect)
    live.reads.clear()
    events: list[ProgressEvent] = []
    with ManagedDataset.observe_progress(events.append):
        parent.update(output=tmp_path / "next")
    assert live.reads == [9, SECOND]
    assert _counted(events) == {
        ("Чтение проекта 7", 1, 1),
        ("Задачи проекта 7 без повторного чтения", 3, 3),
        ("CSV без повторного чтения", 1, 1),
        (f"Чтение CSV {SECOND} · объект изменился", 1, 1),
    }


def test_python_update_names_why_it_reads_a_whole_source(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = initialize(tmp_path / "parent")
    added = "s3://bucket/added.csv"
    live.objects[added] = [box("added.jpg", "added")]
    path = parent.directory / "dataset.yaml"
    metadata = yaml.safe_load(path.read_text())
    metadata["sources"].append({"type": "s3-csv", "uri": added})
    path.write_text(yaml.safe_dump(metadata))
    unchanged = live.inspect

    def inspect(source: ManagedSource) -> ObservedSource:
        observed = unchanged(source)
        if isinstance(observed, ObservedObject):
            return observed.model_copy(update={"etag": None}) if observed.uri == FIRST else observed
        return observed.model_copy(update={"host": "https://moved.example"})

    monkeypatch.setattr(live, "inspect", inspect)
    events: list[ProgressEvent] = []
    with ManagedDataset.observe_progress(events.append):
        parent.update(output=tmp_path / "next")
    assert _counted(events) == {
        (f"Чтение CSV {FIRST} · S3 не сообщает версию и ETag", 1, 1),
        ("Чтение проекта 7 · другой сервер или организация", 3, 3),
        ("CSV без повторного чтения", 1, 1),
        (f"Чтение CSV {added} · новый источник", 1, 1),
    }


def test_cli_update_reports_the_parent_and_sources_read_without_their_archives(
    live: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parent = initialize(tmp_path / "legacy")
    _drop_source_archives(parent.directory, expected_parent="0123456789abcdef0123456789abcdef")
    live.tasks[30] = [box("new.jpg", "new", 30)]
    output = tmp_path / "next"
    capsys.readouterr()
    main(["dataset", "update", "--from-dir", str(parent.directory), "--output", str(output)])
    shown = capsys.readouterr().out
    assert f"Чтение CSV {FIRST} · нет архива источника · 1/1 · finished" in shown
    assert "Чтение проекта 7 · нет архива источника · 4/4 · finished" in shown
    assert f"Чтение CSV {SECOND} · нет архива источника · 1/1 · finished" in shown
    assert "без повторного чтения" not in shown
    assert shown.endswith(
        f"Родительская версия ClearML: 0123456789abcdef0123456789abcdef\nОбновлённый черновик: {output}\n"
    )


@pytest.mark.parametrize("expired", [False, True])
def test_cli_update_reports_whether_the_previous_csv_version_was_still_readable(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, expired: bool
) -> None:
    version, gone = "v1", False
    unversioned, read = live.inspect, live.read

    def inspect(source: ManagedSource) -> ObservedSource:
        observed = unversioned(source)
        if isinstance(observed, ObservedObject) and observed.uri == FIRST:
            return observed.model_copy(update={"version_id": version})
        return observed

    def read_version(source: ObservedSource, task_id: int | None = None) -> tuple[ObservedSource, pd.DataFrame]:
        if gone and isinstance(source, ObservedObject) and source.version_id == "v1":
            raise ManagedDatasetError("S3 no longer serves this version.")
        return read(source, task_id)

    monkeypatch.setattr(live, "inspect", inspect)
    monkeypatch.setattr(live, "read", read_version)
    parent = initialize(tmp_path / "legacy")
    _drop_source_archives(parent.directory)
    version, gone = "v2", expired
    output = tmp_path / "next"
    capsys.readouterr()
    main(["dataset", "update", "--from-dir", str(parent.directory), "--output", str(output)])
    shown = capsys.readouterr().out
    outcome = "0/1 · failed" if expired else "1/1 · finished"
    assert f"Чтение предыдущей версии CSV {FIRST} · {outcome}" in shown
    assert shown.endswith(f"Обновлённый черновик: {output}\n")


def test_new_winner_restores_image_and_repartitions_older_rows(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "initial", raw=True)
    path = parent.directory / "dataset.csv"
    old = pd.read_csv(path)
    old.loc[old.image_name == "other.jpg"].to_csv(path, index=False)
    live.tasks[98] = [box("steel.jpg", "restored", 98)]
    live.reads.clear()
    next_dataset = parent.update(output=tmp_path / "updated")
    assert live.reads == [98]
    current = pd.read_csv(next_dataset.directory / "dataset.csv")
    assert current.loc[current.image_name == "steel.jpg", "instance_label"].tolist() == ["restored"]
    obsolete = pd.read_csv(next_dataset.directory / "extended/obsolete.csv.tar.gz")
    assert set(obsolete.task_id) == {12, 20}


def test_reorder_csv_sources_replays_in_declared_order(live: Sources, tmp_path: Path) -> None:
    dataset = initialize(tmp_path / "original")
    path = dataset.directory / "dataset.yaml"
    metadata = yaml.safe_load(path.read_text())
    metadata["sources"] = [metadata["sources"][2], metadata["sources"][1], metadata["sources"][0]]
    path.write_text(yaml.safe_dump(metadata))
    live.reads.clear()
    updated = dataset.update(output=tmp_path / "reordered")
    assert live.reads == []
    rows = pd.read_csv(updated.directory / "dataset.csv")
    assert rows.loc[rows.image_name == "other.jpg", "instance_label"].tolist() == ["second"]
    assert [s.identity[1] for s in updated.metadata.sources] == [SECOND, 7, FIRST]


def test_removed_task_selects_unchanged_csv_fallback_and_preserves_known_split(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "parent")
    path = parent.directory / "dataset.csv"
    rows = pd.read_csv(path, dtype={"split": str})
    rows.loc[rows.image_name == "steel.jpg", "split"] = "val"
    rows.to_csv(path, index=False)
    del live.tasks[20], live.tasks[12]
    live.reads.clear()
    child = parent.update(output=tmp_path / "fallback")
    assert live.reads == []
    result = pd.read_csv(child.directory / "dataset.csv")
    assert result.loc[result.image_name == "steel.jpg", "instance_label"].tolist() == ["csv"]
    assert result.loc[result.image_name == "steel.jpg", "split"].tolist() == ["val"]
    assert pd.read_csv(child.directory / "extended/obsolete.csv.tar.gz").empty


def test_changed_object_failure_preserves_generation(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = initialize(tmp_path / "original")
    initial = {name: (dataset.directory / name).read_bytes() for name in ROOT_FILES}
    inspect = live.inspect
    monkeypatch.setattr(
        live,
        "inspect",
        lambda source: (
            inspect(source).model_copy(update={"etag": "changed"}) if source.identity[1] == FIRST else inspect(source)
        ),
    )
    live.objects[FIRST][0]["task_id"] = "invalid"
    output = tmp_path / "failed"
    with pytest.raises(ManagedDatasetError, match="task_id"):
        dataset.update(output=output)
    assert not output.exists()
    assert {name: (dataset.directory / name).read_bytes() for name in ROOT_FILES} == initial


def test_unchanged_reviewed_generation_preserves_every_extended_archive_byte(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "source", raw=True, save_tasks=True)
    path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(path, dtype=str).fillna("")
    reviewed["split"] = "val"
    reviewed["task_name"] = "reviewer-owned metadata"
    reviewed.to_csv(path, index=False)
    live.reads.clear()

    result = parent.update(output=tmp_path / "copy", raw=True, save_tasks=True)

    assert live.reads == []
    for archive in (parent.directory / "extended").rglob("*.tar.gz"):
        relative = archive.relative_to(parent.directory)
        assert (result.directory / relative).read_bytes() == archive.read_bytes(), relative
    from cveta2.adapters.files.managed import read_snapshot

    assert read_snapshot(parent.directory).same_source_history(read_snapshot(result.directory))


def test_new_source_rows_require_reviewer_split_on_first_and_incremental_fetch(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live.objects[FIRST][1]["split"] = "train"
    original = initialize(tmp_path / "initial")
    init_rows = pd.read_csv(original.directory / "dataset.csv")
    assert init_rows.loc[init_rows.image_name == "other.jpg", "split"].isna().all()
    live.objects[SECOND].append({**box("fresh.jpg", "candidate"), "split": "test"})
    inspect = live.inspect
    monkeypatch.setattr(
        live,
        "inspect",
        lambda source: (
            inspect(source).model_copy(update={"etag": "rev2"}) if source.identity[1] == SECOND else inspect(source)
        ),
    )
    live.reads.clear()
    child = original.update(output=tmp_path / "updated")
    assert live.reads == [SECOND]
    updated = pd.read_csv(child.directory / "dataset.csv")
    assert updated.image_name.tolist().count("fresh.jpg") == 1
    assert updated.loc[updated.image_name == "fresh.jpg", "split"].isna().all()


def test_remote_update_pins_parent_and_checkout_only_drops_generated_map(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    from types import SimpleNamespace

    from cveta2 import ManagedDataset
    from cveta2.adapters.files.managed import read_snapshot
    from tests.managed.test_get import _REFERENCE, _DatasetService

    store = _DatasetService(tmp_path)
    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(Dataset=store))
    named = ManagedDataset.update_from(_REFERENCE, output=tmp_path / "named")
    assert read_snapshot(named.directory).expected_parent == "old"
    assert named.metadata.classes is None
    checkout = ManagedDataset.get(version_id="new", output=tmp_path / "checkout")
    clean = checkout.update(output=tmp_path / "clean")
    assert read_snapshot(clean.directory).expected_parent == "new"
    assert clean.metadata.classes is None
    metadata = checkout.directory / "dataset.yaml"
    data = yaml.safe_load(metadata.read_bytes())
    data["classes"] = {"3": {"name": "manual", "is_empty": True}}
    metadata.write_text(yaml.safe_dump(data))
    edited = checkout.update(output=tmp_path / "edited")
    assert edited.metadata.classes is not None
    assert edited.metadata.classes["3"].name == "manual"
    assert 20 in live.reads


@pytest.mark.usefixtures("live")
@pytest.mark.parametrize(
    ("selector", "parent"), [(["Quality/Steel/Surface defects"], "old"), (["--from-version", "new"], "new")]
)
def test_cli_remote_update_prints_the_pinned_parent_before_the_draft(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    selector: list[str],
    parent: str,
) -> None:
    import sys
    from types import SimpleNamespace

    from tests.managed.test_get import _DatasetService

    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(Dataset=_DatasetService(tmp_path)))
    output = tmp_path / "next"
    main(["dataset", "update", *selector, "--output", str(output)])
    assert capsys.readouterr().out.endswith(f"Родительская версия ClearML: {parent}\nОбновлённый черновик: {output}\n")


def test_newly_requested_per_task_archive_contains_original_annotations(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "base")
    path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(path, dtype=str).fillna("")
    reviewed.loc[reviewed.image_name == "steel.jpg", "instance_label"] = "curated"
    reviewed.to_csv(path, index=False)
    live.reads.clear()
    child = parent.update(output=tmp_path / "with-extra", save_tasks=True)
    assert live.reads == []
    assert pd.read_csv(child.directory / "extended/.tasks/task_20.csv.tar.gz").instance_label.tolist() == [
        "new",
        "new2",
    ]
    assert pd.read_csv(child.directory / "dataset.csv").instance_label.tolist().count("curated") == 2


def test_changed_job_and_newly_readable_task_refresh_partitions(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.domain.managed.metadata import ManagedSource
    from cveta2.domain.managed.snapshot import ObservedJob, ObservedProject, ObservedSource
    from tests.managed.test_init import STAMP

    inspect = live.inspect
    reopened = False

    def observe(source: ManagedSource) -> ObservedSource:
        result = inspect(source)
        if not isinstance(result, ObservedProject):
            return result
        revised = []
        for task in result.tasks:
            current = task
            if task.task_id == 12:
                job = ObservedJob(
                    job_id=901,
                    type="annotation",
                    start_frame=0,
                    stop_frame=10,
                    stage="validation" if reopened else "acceptance",
                    state="completed",
                    updated_at=STAMP,
                )
                current = task.model_copy(update={"jobs": [job]})
            if task.task_id == 21 and not reopened:
                current = task.model_copy(update={"outcome": "no-data"})
            revised.append(current)
        return result.model_copy(update={"tasks": revised})

    monkeypatch.setattr(live, "inspect", observe)
    original = initialize(tmp_path / "a")
    assert 21 not in live.reads
    reopened = True
    live.tasks[12][0]["task_completed"] = False
    live.reads.clear()
    changed = original.update(output=tmp_path / "b")
    assert live.reads == [12, 21]
    assert set(pd.read_csv(changed.directory / "extended/in_progress.csv.tar.gz").task_id) == {12, 21}
    assert pd.read_csv(changed.directory / "extended/obsolete.csv.tar.gz").empty


def test_checkout_restores_published_split_across_locally_curated_generations(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    from cveta2 import ManagedDataset

    version = initialize(tmp_path / "version")
    metadata = version.directory / "dataset.yaml"
    metadata.write_text(metadata.read_text() + "classes: {}\n")
    root_csv = version.directory / "dataset.csv"
    published = pd.read_csv(root_csv, dtype=str).fillna("")
    published["split"] = published.image_name.map({"steel.jpg": "val", "other.jpg": "train"})
    published.to_csv(root_csv, index=False)
    remote = Mock(id="published", project="Quality/Steel")
    remote.name = "defects"
    remote.is_final.return_value = True
    remote.list_files.return_value = [
        path.relative_to(version.directory).as_posix() for path in version.directory.rglob("*") if path.is_file()
    ]
    remote.get_local_copy.return_value = str(version.directory)
    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(Dataset=Mock(get=Mock(return_value=remote))))
    checkout = ManagedDataset.get(version_id="published", output=tmp_path / "checkout")
    edited = published.loc[published.image_name != "steel.jpg"].assign(split="test")
    edited.to_csv(checkout.directory / "dataset.csv", index=False)

    first = checkout.update(output=tmp_path / "kept-absent")
    second = first.update(output=tmp_path / "still-absent")
    assert set(pd.read_csv(second.directory / "dataset.csv").image_name) == {"other.jpg"}
    live.tasks[99] = [box("steel.jpg", "restored", 99), box("other.jpg", "replaced", 99)]
    restored = second.update(output=tmp_path / "restored")
    actual = pd.read_csv(restored.directory / "dataset.csv").set_index("image_name")
    assert actual.loc["steel.jpg", "split"] == "val"
    assert actual.loc["other.jpg", "split"] == "test"


def test_lower_task_finishing_late_keeps_reviewed_removal(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "initial")
    csv = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(csv)
    reviewed.loc[reviewed.image_name != "steel.jpg"].to_csv(csv, index=False)
    live.tasks[15] = [box("steel.jpg", "late completion", 15)]
    result = parent.update(output=tmp_path / "next")
    assert set(pd.read_csv(result.directory / "dataset.csv").image_name) == {"other.jpg"}


def test_numbered_csv_wins_by_task_id_and_reorder_breaks_a_tie(live: Sources, tmp_path: Path) -> None:
    live.objects[FIRST][0].update(task_id=44, instance_label="first copy")
    live.objects[SECOND].append(box("steel.jpg", "second copy", 44))
    parent = initialize(tmp_path / "initial")
    csv = pd.read_csv(parent.directory / "dataset.csv")
    assert csv.loc[csv.image_name == "steel.jpg", "instance_label"].tolist() == ["first copy"]
    path = parent.directory / "dataset.yaml"
    definition = yaml.safe_load(path.read_bytes())
    definition["sources"].reverse()
    path.write_text(yaml.safe_dump(definition))
    updated = parent.update(output=tmp_path / "reordered")
    rows = pd.read_csv(updated.directory / "dataset.csv")
    assert rows.loc[rows.image_name == "steel.jpg", "instance_label"].tolist() == ["second copy"]


@pytest.mark.parametrize("task_id", [None, 42])
def test_changed_csv_keeps_review_edits_only_for_unchanged_source_rows(
    task_id: int | None, live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.domain.managed.metadata import ManagedSource
    from cveta2.domain.managed.snapshot import ObservedSource

    inspect_source = live.inspect
    old_rows = [box("reviewed.jpg", "original", task_id), box("revised.jpg", "before", task_id)]
    live.objects[FIRST] = old_rows
    revision = "v1"

    def inspect(source: ManagedSource) -> ObservedSource:
        observed = inspect_source(source)
        return observed.model_copy(update={"etag": revision}) if source.identity[1] == FIRST else observed

    monkeypatch.setattr(live, "inspect", inspect)
    parent = initialize(tmp_path / "initial")
    csv = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(csv)
    reviewed.loc[reviewed.image_name.isin(["reviewed.jpg", "revised.jpg"]), "instance_label"] = "curated"
    reviewed.to_csv(csv, index=False)
    revision = "v2"
    live.objects[FIRST] = [old_rows[0], box("revised.jpg", "after", task_id)]
    updated = parent.update(output=tmp_path / "updated")
    rows = pd.read_csv(updated.directory / "dataset.csv").set_index("image_name")
    assert rows.loc["reviewed.jpg", "instance_label"] == "curated"
    assert rows.loc["revised.jpg", "instance_label"] == "after"


def test_saved_classes_refresh_full_class_api_response_on_unchanged_sources(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cveta2.domain.class_registry import ApiClass

    entry = {"number": 42, "id": 91, "name": "Unused", "threshold": 0.75, "isCritical": True, "description": "extra"}
    removed = {"number": -1, "id": 8, "name": "Removed", "threshold": 0.1}
    added = {"number": 0, "id": 9, "name": "Added", "threshold": 0.5}
    response = [entry, removed]
    calls = []

    def fetch(url: str) -> list[ApiClass]:
        calls.append(url)
        return [ApiClass.model_validate(record) for record in response]

    monkeypatch.setattr(live, "fetch_registry", fetch)
    parent = initialize(tmp_path / "initial")
    initial = {"retired": False, "old_names": [], "is_empty": False}
    assert load_classes(parent.directory) == [{"api": removed, **initial}, {"api": entry, **initial}]
    reviewed = {"retired": True, "old_names": ["Legacy"], "is_empty": True}
    saved = [{"api": removed, **initial}, {"api": dict(entry), **reviewed}]
    (parent.directory / "classes.yaml").write_text(yaml.safe_dump({"classes": saved}), encoding="utf-8")
    entry["name"] = "Renamed"
    response[:] = [added, entry]
    live.reads.clear()
    child = parent.update(output=tmp_path / "next")
    assert load_classes(child.directory) == [{"api": added, **initial}, {"api": entry, **reviewed}]
    assert live.reads == []
    assert calls == ["https://registry.example/classes"] * 2
    output = capsys.readouterr().err
    assert "#42 name: 'Unused' → 'Renamed'" in output
    assert "#-1 − Removed" in output
    assert "#0 + Added" in output
    assert load_classes(parent.directory) == saved


def test_unobserved_reopening_keeps_reviewed_images_after_timestamp_change(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cveta2.domain.managed.metadata import ManagedSource
    from cveta2.domain.managed.snapshot import ObservedProject, ObservedSource

    parent = initialize(tmp_path / "parent")
    path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(path)
    reviewed = reviewed.loc[reviewed.image_name != "steel.jpg"].assign(instance_label="reviewed")
    pd.concat([reviewed, reviewed.assign(image_name="manual.jpg")]).to_csv(path, index=False)
    inspect = live.inspect

    def observe(source: ManagedSource) -> ObservedSource:
        observed = inspect(source)
        if isinstance(observed, ObservedProject):
            for task in observed.tasks:
                if task.task_id == 20:
                    return observed.model_copy(
                        update={
                            "tasks": [
                                t.model_copy(update={"updated_at": "2026-12-02T00:00:00Z"}) if t == task else t
                                for t in observed.tasks
                            ]
                        }
                    )
        return observed

    monkeypatch.setattr(live, "inspect", observe)
    live.tasks[20] = [box("steel.jpg", "changed", 20)]
    live.reads.clear()
    child = parent.update(output=tmp_path / "child")
    assert live.reads == []
    assert pd.read_csv(child.directory / "dataset.csv").set_index("image_name").instance_label.to_dict() == {
        "other.jpg": "reviewed",
        "manual.jpg": "reviewed",
    }


def test_update_from_inventory_without_source_archives(live: Sources, tmp_path: Path) -> None:
    parent = initialize(tmp_path / "parent", raw=True)
    snapshot = load_fetch(parent.directory)
    for archive in list(snapshot["extended"]["archives"]):
        if archive.startswith("extended/sources/"):
            (parent.directory / archive).unlink()
            snapshot["extended"]["archives"].remove(archive)
    save_fetch(parent.directory, snapshot)
    path = parent.directory / "dataset.csv"
    reviewed = pd.read_csv(path)
    reviewed.loc[reviewed.image_name == "other.jpg"].assign(instance_label="reviewed").to_csv(path, index=False)
    live.tasks[30] = [box("new.jpg", "new", 30)]
    live.reads.clear()
    child = parent.update(output=tmp_path / "child")
    assert live.reads == [FIRST, 30, SECOND]
    assert pd.read_csv(child.directory / "dataset.csv").set_index("image_name").instance_label.to_dict() == {
        "other.jpg": "reviewed",
        "new.jpg": "new",
    }
    live.tasks[40] = [box("another.jpg", "new", 40)]
    live.reads.clear()
    child.update(output=tmp_path / "next")
    assert live.reads == [40]


def test_two_segments_finish_reopen_and_regain_the_whole_image_winner(live: Sources, tmp_path: Path) -> None:
    first = regular_job(20).model_copy(update={"stop_frame": 0, "state": "in progress"})
    second = first.model_copy(update={"job_id": 201, "start_frame": 1, "stop_frame": 1})
    live.jobs[20] = [first, second]
    live.tasks[20] = [box("steel.jpg", "first", 20), {**box("sibling.jpg", "second", 20), "frame_id": 1}]
    dataset = initialize(tmp_path / "initial")
    for step, (index, stage, state, eligible) in enumerate(
        [
            (0, "acceptance", "completed", False),
            (1, "acceptance", "completed", True),
            (0, "validation", "new", False),
            (0, "validation", "rejected", False),
            (0, "validation", "new", False),
            (0, "acceptance", "new", False),
            (0, "acceptance", "completed", True),
        ]
    ):
        if step == 2:
            path = dataset.directory / "dataset.csv"
            rows = pd.read_csv(path)
            rows.loc[rows.image_name != "sibling.jpg"].to_csv(path, index=False)
            live.tasks[20][1]["instance_label"] = "fresh sibling"
        live.jobs[20][index] = live.jobs[20][index].model_copy(update={"stage": stage, "state": state})
        live.reads.clear()
        dataset = dataset.update(output=tmp_path / f"step-{step}")
        assert live.reads == [20]
        pending = pd.read_csv(dataset.directory / "extended/in_progress.csv.tar.gz")
        assert (20 in pending.task_id.to_numpy()) == (not eligible)
        rows = pd.read_csv(dataset.directory / "dataset.csv").set_index("image_name")
        assert rows.loc["steel.jpg", "instance_label"] == ("first" if eligible else "old")
        if eligible:
            assert rows.loc["sibling.jpg", "instance_label"] == ("second" if step == 1 else "fresh sibling")
        else:
            assert "sibling.jpg" not in rows.index


def test_regular_membership_reuses_surviving_frames_and_defers_additions(live: Sources, tmp_path: Path) -> None:
    first = regular_job(20).model_copy(update={"stop_frame": 1})
    second = first.model_copy(update={"job_id": 201, "start_frame": 1, "stop_frame": 2})
    live.jobs[20] = [first, second]
    live.tasks[20] = [
        {**box(name, name, 20), "frame_id": frame} for frame, name in enumerate(["steel.jpg", "overlap.jpg", "old.jpg"])
    ]
    dataset = initialize(tmp_path / "first")
    live.jobs[20] = [first, second.model_copy(update={"job_id": 202})]
    live.tasks[20][-1] = {**box("new.jpg", "new", 20), "frame_id": 2}
    live.reads.clear()
    dataset = dataset.update(output=tmp_path / "membership")
    assert live.reads == []
    assert set(pd.read_csv(dataset.directory / "dataset.csv").image_name) == {"other.jpg", "steel.jpg", "overlap.jpg"}
    live.jobs[20][1] = live.jobs[20][1].model_copy(update={"state": "new"})
    dataset = dataset.update(output=tmp_path / "changed")
    assert live.reads == [20]
    pending = pd.read_csv(dataset.directory / "extended/in_progress.csv.tar.gz")
    assert set(pending.loc[pending.task_id == 20].image_name) == {"steel.jpg", "overlap.jpg", "new.jpg"}


def test_adding_first_regular_job_defers_previously_unowned_rows(live: Sources, tmp_path: Path) -> None:
    live.jobs[20] = []
    dataset = initialize(tmp_path / "empty")
    live.jobs[20] = [regular_job(20)]
    live.reads.clear()
    dataset = dataset.update(output=tmp_path / "added")
    assert live.reads == []
    rows = pd.read_csv(dataset.directory / "dataset.csv").set_index("image_name")
    assert rows.loc["steel.jpg", "instance_label"] == "old"


def test_removing_unfinished_overlap_uses_surviving_job_position(live: Sources, tmp_path: Path) -> None:
    first = regular_job(20)
    live.jobs[20] = [first, first.model_copy(update={"job_id": 201, "state": "new"})]
    for row in live.tasks[20]:
        row["job_state"] = "new"
    dataset = initialize(tmp_path / "overlap")
    live.reads.clear()
    live.jobs[20] = [first]
    dataset = dataset.update(output=tmp_path / "survivor")
    assert live.reads == []
    rows = pd.read_csv(dataset.directory / "dataset.csv")
    assert rows.loc[rows.task_id == 20, "job_state"].tolist() == ["completed", "completed"]


@pytest.mark.parametrize("kind", ["ground_truth", "consensus_replica"])
def test_special_job_edits_keep_reviewed_deletion_and_overlapping_archive(
    live: Sources, tmp_path: Path, kind: str
) -> None:
    regular = regular_job(20)
    special = regular.model_copy(update={"type": kind, "job_id": 201, "state": "new"})
    dataset = initialize(tmp_path / "initial")
    csv = dataset.directory / "dataset.csv"
    reviewed = pd.read_csv(csv)
    reviewed.loc[reviewed.image_name != "steel.jpg"].to_csv(csv, index=False)
    for step, jobs in enumerate(
        ([regular, special], [regular, special.model_copy(update={"state": "completed"})], [regular])
    ):
        live.jobs[20] = jobs
        live.reads.clear()
        dataset = dataset.update(output=tmp_path / str(step), save_tasks=True)
        assert live.reads == []
        assert pd.read_csv(dataset.directory / "dataset.csv").image_name.tolist() == ["other.jpg"]
        archive = pd.read_csv(dataset.directory / "extended/.tasks/task_20.csv.tar.gz")
        assert archive.instance_label.tolist() == ["new", "new2"]
        assert archive.task_completed.all()
        snapshot = load_fetch(dataset.directory)
        observed = next(task for task in snapshot["sources"][1]["tasks"] if task["task_id"] == 20)
        assert observed["jobs"] == [job.model_dump() for job in jobs]


def test_staggered_job_replacement_defers_overlapping_annotations_through_shortcut(
    live: Sources, tmp_path: Path
) -> None:
    first = regular_job(20)
    added = first.model_copy(update={"job_id": 201})
    dataset = initialize(tmp_path / "initial")
    live.reads.clear()
    live.jobs[20] = [first, added]
    dataset = dataset.update(output=tmp_path / "added")
    dataset = dataset.update(output=tmp_path / "unchanged")
    live.jobs[20] = [added]
    dataset = dataset.update(output=tmp_path / "replacement")
    assert live.reads == []
    rows = pd.read_csv(dataset.directory / "dataset.csv")
    assert rows.loc[rows.image_name == "steel.jpg", "instance_label"].tolist() == ["old"]
    live.jobs[20] = [added.model_copy(update={"state": "new"})]
    dataset = dataset.update(output=tmp_path / "open")
    live.jobs[20] = [added]
    dataset = dataset.update(output=tmp_path / "complete")
    assert live.reads == [20, 20]
    rows = pd.read_csv(dataset.directory / "dataset.csv")
    assert rows.loc[rows.image_name == "steel.jpg", "instance_label"].tolist() == ["new", "new2"]
