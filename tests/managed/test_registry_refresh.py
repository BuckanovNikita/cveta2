"""Managed update refreshes the saved registry by number and rewrites merged labels to current names."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.classes import rewrite_labels
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.registry import SavedClasses, registry_changes


def _api(number: int, name: str, **extra: Any) -> dict[str, Any]:
    return {"id": 100 + number, "number": number, "name": name, "threshold": 0.5, **extra}


def _entry(
    api: dict[str, Any], *, retired: bool = False, old: tuple[str, ...] = (), empty: bool = False
) -> dict[str, Any]:
    return {"api": api, "retired": retired, "old_names": list(old), "is_empty": empty}


def _saved(*entries: dict[str, Any]) -> SavedClasses:
    return SavedClasses.model_validate({"classes": list(entries)})


def _records(*records: dict[str, Any]) -> list[ApiClass]:
    return [ApiClass.model_validate(record) for record in records]


def _dump(classes: SavedClasses) -> list[dict[str, Any]]:
    return [entry.model_dump(mode="json", exclude_unset=True) for entry in classes.classes]


def test_reviewed_flags_follow_their_numbers_through_renames_reordering_and_new_ids() -> None:
    saved = _saved(_entry(_api(7, "car")), _entry(_api(8, "bus"), empty=True))
    renamed = _api(7, "automobile", id=555, color="#ff0000")

    refreshed = saved.refreshed(_records(_api(9, "van"), _api(8, "bus"), renamed))

    assert _dump(refreshed) == [
        _entry(renamed, old=("car",)),
        _entry(_api(8, "bus"), empty=True),
        _entry(_api(9, "van")),
    ]


def test_rename_history_keeps_each_former_name_once_and_never_the_current_one() -> None:
    saved = _saved(_entry(_api(7, "car"), empty=True))
    history = []
    for name in ("automobile", "sedan", "sedan", "car", "sedan"):
        saved = saved.refreshed(_records(_api(7, name)))
        history.append((saved.classes[0].old_names, saved.classes[0].is_empty))

    assert history == [
        (["car"], True),
        (["car", "automobile"], True),
        (["car", "automobile"], True),
        (["automobile", "sedan"], True),
        (["automobile", "car"], True),
    ]


def test_a_number_missing_from_the_api_is_retired_once_and_then_left_as_reviewed() -> None:
    bus = _api(8, "bus", color="#00ff00")
    saved = _saved(_entry(_api(7, "car")), _entry(bus, old=("omnibus",)))

    retired = saved.refreshed(_records(_api(7, "car")))

    assert _dump(retired) == [_entry(_api(7, "car")), _entry(bus, retired=True, old=("omnibus",), empty=True)]
    reviewed = retired.model_copy(
        update={"classes": [retired.classes[0], retired.classes[1].model_copy(update={"is_empty": False})]}
    )
    again = reviewed.refreshed(_records(_api(7, "car")))
    assert _dump(again) == [_entry(_api(7, "car")), _entry(bus, retired=True, old=("omnibus",))]


def test_a_retired_number_returned_by_the_api_is_a_conflict_naming_every_such_number() -> None:
    saved = _saved(
        _entry(_api(7, "car")),
        _entry(_api(8, "bus"), retired=True, empty=True),
        _entry(_api(9, "tram"), retired=True),
    )

    with pytest.raises(ManagedDatasetError) as raised:
        saved.refreshed(_records(_api(7, "car"), _api(8, "coach"), _api(9, "tram")))

    message = str(raised.value)
    assert "registry numbers 8, 9" in message
    assert "retired" in message
    assert "coach" not in message


def test_the_report_names_additions_field_changes_and_retirements_once() -> None:
    saved = _saved(
        _entry(_api(7, "car", color="red")),
        _entry(_api(8, "bus")),
        _entry(_api(9, "tram"), retired=True),
    )
    records = _records(_api(-1, "Нет дефектов"), _api(7, "automobile", threshold=0.75, note="new"))

    refreshed = saved.refreshed(records)
    again = refreshed.refreshed(records)

    assert registry_changes(saved, refreshed) == (
        "#-1 + Нет дефектов",
        "#7 − color='red'",
        "#7 name: 'car' → 'automobile'",
        "#7 + note='new'",
        "#7 threshold: 0.5 → 0.75",
        "#8 − bus (retired)",
    )
    assert registry_changes(refreshed, again) == ()


def _rows(*boxes: tuple[str, str]) -> pd.DataFrame:
    """Rows of (shape, label) with a reviewer column that the rewrite leaves alone."""
    return pd.DataFrame([{"instance_shape": shape, "instance_label": label, "note": label} for shape, label in boxes])


def test_merged_labels_take_the_current_name_and_ambiguous_or_unknown_labels_stay_for_review() -> None:
    classes = _saved(
        _entry(_api(7, "sedan"), old=("car", "automobile", "auto")),
        _entry(_api(8, "bus"), retired=True, old=("omnibus",)),
        _entry(_api(9, "van"), old=("auto",)),
        _entry(_api(12, "truck")),
    )
    rows = _rows(
        ("box", "car"),
        ("box", "automobile"),
        ("box", "sedan"),
        ("box", "car"),
        ("box", "omnibus"),
        ("box", "auto"),
        ("box", "bicycle"),
        ("none", ""),
        ("polygon", "car"),
    )
    original = rows.copy()

    rewritten, report = rewrite_labels(rows, classes)

    assert rewritten.instance_label.tolist() == [
        "sedan",
        "sedan",
        "sedan",
        "sedan",
        "bus",
        "auto",
        "bicycle",
        "",
        "car",
    ]
    assert rewritten.note.tolist() == original.note.tolist()
    pd.testing.assert_frame_equal(rows, original)
    assert report == (
        "#7 label 'automobile' → 'sedan' in 1 box",
        "#7 label 'car' → 'sedan' in 2 boxes",
        "#8 label 'omnibus' → 'bus' in 1 box",
    )
    again, repeated = rewrite_labels(rewritten, classes)
    assert again is rewritten
    assert repeated == ()


def test_an_active_name_keeps_its_boxes_when_another_number_lists_it_as_history() -> None:
    classes = _saved(_entry(_api(7, "automobile"), old=("car",)), _entry(_api(12, "car")))
    rows = _rows(("box", "car"))

    rewritten, report = rewrite_labels(rows, classes)

    assert rewritten is rows
    assert report == ()


def test_one_name_returned_for_two_numbers_is_refused_before_anything_is_saved() -> None:
    records = _records(_api(7, "car"), _api(8, "bus"), _api(12, "car"))

    with pytest.raises(ManagedDatasetError) as initial:
        SavedClasses.initial(records)
    with pytest.raises(ManagedDatasetError) as refreshed:
        _saved(_entry(_api(7, "car")), _entry(_api(8, "bus"))).refreshed(records)

    for raised in (initial, refreshed):
        assert "registry numbers 7, 12" in str(raised.value)
        assert "car" not in str(raised.value)


def test_saved_classes_refuse_two_active_entries_with_one_name_and_allow_a_retired_namesake() -> None:
    with pytest.raises(ValueError, match="active classes 7, 12"):
        _saved(_entry(_api(7, "car")), _entry(_api(12, "car")))

    kept = _saved(_entry(_api(7, "car"), retired=True, empty=True), _entry(_api(12, "car")))

    assert [entry.api.number for entry in kept.classes] == [7, 12]
