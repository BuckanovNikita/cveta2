"""Managed update carries class expectations across registry changes and rewrites merged labels."""

from __future__ import annotations

from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

import pandas as pd
import pytest
import yaml

from cveta2 import ManagedDataset
from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.interfaces.cli import main
from tests.managed.layout import ROOT_FILES, load_classes
from tests.managed.test_init import FIRST, SECOND, Sources, initialize
from tests.managed.test_init import box as tiny_box

if TYPE_CHECKING:
    from pathlib import Path


def _api(number: int, name: str, **extra: Any) -> dict[str, Any]:
    return {"id": 100 + number, "number": number, "name": name, "threshold": 0.5, **extra}


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Sources:
    """Label boxes with registry names: a car on every source and a bus on the road image."""
    reader = Sources()
    reader.tasks = {20: [box("road.jpg", "car", 20), apart(box("road.jpg", "bus", 20))]}
    reader.objects = {FIRST: [box("street.jpg", "car")], SECOND: [box("lane.jpg", "car")]}
    serve(reader, _api(7, "car"), _api(8, "bus"))
    monkeypatch.setattr("cveta2.composition.managed_sources.open_sources", lambda: nullcontext(reader))
    return reader


def box(image: str, label: str, task: int | None = None) -> dict[str, object]:
    """Build a fixture box large enough to train on, so it counts for its class as publication would."""
    return {**tiny_box(image, label, task), "bbox_x_br": 13, "bbox_y_br": 14}


def apart(row: dict[str, object]) -> dict[str, object]:
    """Move a fixture box clear of the others on its image."""
    return {**row, "bbox_x_tl": 50, "bbox_y_tl": 50, "bbox_x_br": 60, "bbox_y_br": 60}


def serve(reader: Sources, *records: dict[str, Any]) -> None:
    reader.registry = [ApiClass.model_validate(record) for record in records]


def labels(directory: Path, name: str = "dataset.csv") -> list[tuple[str, str]]:
    rows = pd.read_csv(directory / name, dtype=str, keep_default_na=False)
    return sorted(zip(rows.image_name, rows.instance_label, strict=True))


def source_labels(directory: Path) -> set[str]:
    return {
        label
        for archive in sorted((directory / "extended/sources").glob("*.csv.tar.gz"))
        for label in pd.read_csv(archive, dtype=str, keep_default_na=False).instance_label
    }


def entry(directory: Path, number: int) -> dict[str, Any]:
    return next(item for item in load_classes(directory) if item["api"]["number"] == number)


def test_renaming_car_twice_rewrites_merged_labels_and_keeps_both_former_names(
    live: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = initialize(tmp_path / "car")
    serve(live, _api(7, "automobile"), _api(8, "bus"))
    capsys.readouterr()
    automobile = dataset.update(output=tmp_path / "automobile")
    shown = capsys.readouterr().err
    assert "#7 name: 'car' → 'automobile'" in shown
    assert "#7 label 'car' → 'automobile' in 3 boxes" in shown
    serve(live, _api(7, "sedan"), _api(8, "bus"))
    sedan = automobile.update(output=tmp_path / "sedan")
    repeated = sedan.update(output=tmp_path / "repeated")

    assert labels(sedan.directory) == [
        ("lane.jpg", "sedan"),
        ("road.jpg", "bus"),
        ("road.jpg", "sedan"),
        ("street.jpg", "sedan"),
    ]
    assert entry(sedan.directory, 7) == {
        "api": _api(7, "sedan"),
        "retired": False,
        "old_names": ["car", "automobile"],
        "is_empty": False,
    }
    assert source_labels(sedan.directory) == {"car", "bus"}
    for name in ("classes.yaml", "dataset.csv"):
        assert (repeated.directory / name).read_bytes() == (sedan.directory / name).read_bytes()


def test_the_update_command_prints_registry_changes_and_rewritten_labels(
    live: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = initialize(tmp_path / "car")
    serve(live, _api(7, "automobile"), _api(9, "van"))
    capsys.readouterr()
    main(["dataset", "update", "--from-dir", str(dataset.directory), "--output", str(tmp_path / "next")])
    shown = capsys.readouterr().out
    report = (
        "Снимок источников · #7 name: 'car' → 'automobile'\n"
        "#8 − bus (retired)\n"
        "#9 + van\n"
        "#7 label 'car' → 'automobile' in 3 boxes · 4/4 · finished"
    )
    assert report in shown
    capsys.readouterr()
    main(["dataset", "update", "--from-dir", str(tmp_path / "next"), "--output", str(tmp_path / "same")])
    assert "Снимок источников" not in capsys.readouterr().out


def review(directory: Path, is_empty: dict[int, bool]) -> None:
    """Edit ``is_empty`` by registry number as a reviewer would."""
    entries = load_classes(directory)
    for item in entries:
        item["is_empty"] = is_empty.get(item["api"]["number"], item["is_empty"])
    (directory / "classes.yaml").write_text(yaml.safe_dump({"classes": entries}, allow_unicode=True), encoding="utf-8")


def checkout(directory: Path, output: Path, monkeypatch: pytest.MonkeyPatch) -> ManagedDataset:
    """Get a version whose ClearML copy holds the files of ``directory``."""
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    remote = Mock(id="published", project="Quality/Steel")
    remote.name = "defects"
    remote.is_final.return_value = True
    remote.list_files.return_value = [
        path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_file()
    ]
    remote.get_local_copy.return_value = str(directory)
    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(Dataset=Mock(get=Mock(return_value=remote))))
    return ManagedDataset.get(version_id="published", output=output)


def test_flags_follow_numbers_through_rename_reordering_and_new_ids_and_new_numbers_start_expected(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve(live, _api(7, "car"), _api(8, "bus"), _api(10, "tram"))
    dataset = initialize(tmp_path / "initial")
    review(dataset.directory, {8: True, 10: True})
    automobile = _api(7, "automobile", id=700, color="#ff0000")
    serve(live, _api(11, "van"), _api(10, "tram", id=1000), automobile, _api(8, "bus"))

    updated = dataset.update(output=tmp_path / "updated")
    checked_out = checkout(updated.directory, tmp_path / "checkout", monkeypatch)

    assert load_classes(checked_out.directory) == [
        {"api": automobile, "retired": False, "old_names": ["car"], "is_empty": False},
        {"api": _api(8, "bus"), "retired": False, "old_names": [], "is_empty": True},
        {"api": _api(10, "tram", id=1000), "retired": False, "old_names": [], "is_empty": True},
        {"api": _api(11, "van"), "retired": False, "old_names": [], "is_empty": False},
    ]


def reviewed_splits(directory: Path) -> None:
    """Assign every image a split so that only class findings remain to verify."""
    path = directory / "dataset.csv"
    pd.read_csv(path, dtype=str, keep_default_na=False).assign(split="train").to_csv(path, index=False)


def class_findings(dataset: ManagedDataset) -> list[tuple[str, str | None, str]]:
    """Return each class finding of offline verification with the image it quarantines."""
    result = dataset.verify()
    return [
        (issue.code, None if issue.row_position is None else result.image_names[issue.row_position], issue.message)
        for issue in result.findings
        if issue.code.endswith("_class")
    ]


def retire_coach(live: Sources, tmp_path: Path) -> ManagedDataset:
    """Rename bus to coach, then drop number 8 from the API while the reviewed road image keeps its box."""
    dataset = initialize(tmp_path / "initial")
    reviewed_splits(dataset.directory)
    serve(live, _api(7, "car"), _api(8, "coach"))
    coach = dataset.update(output=tmp_path / "coach")
    serve(live, _api(7, "car"))
    return coach.update(output=tmp_path / "retired")


def test_a_class_dropped_by_the_api_is_retired_with_its_box_kept_and_forbidden_by_offline_verify(
    live: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    retired = retire_coach(live, tmp_path)

    assert "#8 − coach (retired)" in capsys.readouterr().err
    assert entry(retired.directory, 8) == {
        "api": _api(8, "coach"),
        "retired": True,
        "old_names": ["bus"],
        "is_empty": True,
    }
    assert ("road.jpg", "coach") in labels(retired.directory)
    [(code, image, message)] = class_findings(retired)
    assert (code, image) == ("forbidden_class", "road.jpg")
    assert "class 8 'coach' (retired)" in message


def test_a_retired_class_set_to_expected_keeps_the_override_and_needs_a_surviving_box(
    live: Sources, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    retired = retire_coach(live, tmp_path)
    review(retired.directory, {8: False})
    live.objects[SECOND] = [box("lane.jpg", "car"), apart(box("depot.jpg", "bus"))]
    inspect = live.inspect
    monkeypatch.setattr(
        live,
        "inspect",
        lambda source: (
            inspect(source).model_copy(update={"etag": "v2"}) if source.identity[1] == SECOND else inspect(source)
        ),
    )
    live.reads.clear()
    capsys.readouterr()

    again = retired.update(output=tmp_path / "again")

    assert live.reads == [SECOND]
    shown = capsys.readouterr().err
    assert "#8 label 'bus' → 'coach' in 1 box" in shown
    assert "#8 − coach" not in shown
    assert entry(again.directory, 8) == {
        "api": _api(8, "coach"),
        "retired": True,
        "old_names": ["bus"],
        "is_empty": False,
    }
    assert labels(again.directory) == [
        ("depot.jpg", "coach"),
        ("lane.jpg", "car"),
        ("road.jpg", "car"),
        ("road.jpg", "coach"),
        ("street.jpg", "car"),
    ]
    assert source_labels(again.directory) == {"car", "bus"}
    reviewed_splits(again.directory)
    assert class_findings(again) == []

    path = again.directory / "dataset.csv"
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows.loc[rows.instance_label != "coach"].to_csv(path, index=False)
    [(code, image, message)] = class_findings(again)
    assert (code, image) == ("missing_class", None)
    assert "class 8 'coach' (retired)" in message


def test_car_belongs_to_the_number_whose_current_name_it_is_over_another_numbers_history(
    live: Sources, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = initialize(tmp_path / "initial")
    reviewed_splits(dataset.directory)
    serve(live, _api(7, "automobile"), _api(8, "bus"), _api(12, "car"))
    capsys.readouterr()

    updated = dataset.update(output=tmp_path / "updated")

    shown = capsys.readouterr().err
    assert "#12 + car" in shown
    assert "label 'car'" not in shown
    assert entry(updated.directory, 7)["old_names"] == ["car"]
    assert labels(updated.directory) == labels(dataset.directory)
    [(code, image, message)] = class_findings(updated)
    assert (code, image) == ("missing_class", None)
    assert "class 7 'automobile'" in message


def test_a_label_with_several_historical_matches_and_no_active_one_stays_for_image_review(
    live: Sources, tmp_path: Path
) -> None:
    serve(live, _api(7, "car"), _api(8, "bus"), _api(20, "auto"), _api(21, "lorry"))
    dataset = initialize(tmp_path / "initial")
    reviewed_splits(dataset.directory)
    review(dataset.directory, {20: True, 21: True})
    serve(live, _api(7, "car"), _api(8, "bus"), _api(20, "van"), _api(21, "auto"))
    handed_over = dataset.update(output=tmp_path / "handed-over")
    serve(live, _api(7, "car"), _api(8, "bus"), _api(20, "van"), _api(21, "truck"))
    live.tasks[30] = [box("garage.jpg", "auto", 30)]

    ambiguous = handed_over.update(output=tmp_path / "ambiguous")

    assert entry(ambiguous.directory, 20)["old_names"] == ["auto"]
    assert entry(ambiguous.directory, 21)["old_names"] == ["lorry", "auto"]
    assert ("garage.jpg", "auto") in labels(ambiguous.directory)
    reviewed_splits(ambiguous.directory)
    [(code, image, message)] = class_findings(ambiguous)
    assert (code, image) == ("ambiguous_class", "garage.jpg")
    assert "class 20 'van'" in message
    assert "class 21 'truck'" in message


def generation_files(directory: Path) -> dict[str, bytes]:
    files = (path for path in directory.rglob("*") if path.is_file())
    return {path.relative_to(directory).as_posix(): path.read_bytes() for path in files}


def test_a_retired_number_returned_by_the_api_stops_update_and_leaves_the_saved_generation_usable(
    live: Sources, tmp_path: Path
) -> None:
    retired = retire_coach(live, tmp_path)
    files = generation_files(retired.directory)
    assert files.keys() >= {*ROOT_FILES, "extended/sources/source_0.csv.tar.gz"}
    verified = class_findings(retired)
    serve(live, _api(7, "car"), _api(8, "coach"))
    output = tmp_path / "conflict"

    with pytest.raises(ManagedDatasetError, match=r"registry number 8 again") as raised:
        retired.update(output=output)

    assert "retired" in str(raised.value)
    assert not output.exists()
    assert generation_files(retired.directory) == files
    assert class_findings(ManagedDataset.open(retired.directory)) == verified

    resumed = load_classes(retired.directory)
    next(item for item in resumed if item["api"]["number"] == 8)["retired"] = False
    (retired.directory / "classes.yaml").write_text(yaml.safe_dump({"classes": resumed}), encoding="utf-8")
    serve(live, _api(7, "car"), _api(8, "bus"))
    assert entry(retired.update(output=output).directory, 8) == {
        "api": _api(8, "bus"),
        "retired": False,
        "old_names": ["coach"],
        "is_empty": True,
    }


def test_a_registry_conflict_stops_update_before_promotion_and_inventory(live: Sources, tmp_path: Path) -> None:
    retired = retire_coach(live, tmp_path)
    serve(live, _api(7, "car"), _api(8, "coach"))
    live.calls.clear()
    with pytest.raises(ManagedDatasetError, match=r"registry number 8 again"):
        retired.update(output=tmp_path / "conflict")
    assert live.calls == ["registry"]


def test_fresh_rows_of_a_renamed_class_take_the_new_name_without_undoing_review(live: Sources, tmp_path: Path) -> None:
    live.tasks[21] = [box("yard.jpg", "car", 21)]
    dataset = initialize(tmp_path / "initial")
    path = dataset.directory / "dataset.csv"
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows.loc[rows.image_name == "road.jpg", "instance_label"] = "bus"
    rows.loc[rows.image_name != "yard.jpg"].to_csv(path, index=False)
    serve(live, _api(7, "automobile"), _api(8, "bus"))
    live.tasks[30] = [box("garage.jpg", "car", 30)]
    live.reads.clear()

    updated = dataset.update(output=tmp_path / "updated")

    assert live.reads == [30]
    assert labels(updated.directory) == [
        ("garage.jpg", "automobile"),
        ("lane.jpg", "automobile"),
        ("road.jpg", "bus"),
        ("road.jpg", "bus"),
        ("street.jpg", "automobile"),
    ]
    assert source_labels(updated.directory) == {"car", "bus"}
