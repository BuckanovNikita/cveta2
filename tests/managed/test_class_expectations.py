"""Class expectations of the saved registry, checked identically by offline verify and publication."""

from __future__ import annotations

from typing import Any

import pandas as pd

from cveta2.domain.managed.classes import label_findings, missing_classes
from cveta2.domain.managed.registry import AmbiguousLabel, LabelResolver, SavedClasses


def _entry(number: int, name: str, *, retired: bool = False, old: tuple[str, ...] = (), empty: bool = False) -> Any:
    return {
        "api": {"id": 100 + number, "number": number, "name": name, "threshold": 0.5},
        "retired": retired,
        "old_names": list(old),
        "is_empty": empty,
    }


def saved(*entries: dict[str, Any]) -> SavedClasses:
    return SavedClasses.model_validate({"classes": list(entries)})


def _number(resolver: LabelResolver, label: str) -> int | AmbiguousLabel | None:
    """Reduce a resolution to the registry number, keeping an ambiguity or an unknown label as is."""
    resolved = resolver.identify(label)
    return resolved if resolved is None or isinstance(resolved, AmbiguousLabel) else resolved.api.number


def test_an_active_name_wins_over_the_history_of_another_number() -> None:
    resolver = LabelResolver(saved(_entry(7, "automobile", old=("car",)), _entry(12, "car")))

    assert _number(resolver, "car") == 12
    assert resolver.canonical("car") == "car"


def test_history_and_retired_names_resolve_only_when_unique() -> None:
    resolver = LabelResolver(
        saved(
            _entry(7, "automobile", old=("car", "auto")),
            _entry(8, "bus", retired=True),
            _entry(9, "van", old=("auto",)),
            _entry(10, "truck", retired=True, old=("lorry",)),
        )
    )

    assert _number(resolver, "car") == 7
    assert _number(resolver, "bus") == 8
    assert _number(resolver, "lorry") == 10
    assert _number(resolver, "auto") == AmbiguousLabel(numbers=(7, 9))
    assert _number(resolver, "bicycle") is None
    assert resolver.canonical("car") == "automobile"
    assert resolver.canonical("lorry") == "truck"
    assert resolver.canonical("auto") is None
    assert resolver.canonical("bicycle") is None


def test_a_label_keeps_its_spelling_when_the_current_name_belongs_to_another_number() -> None:
    resolver = LabelResolver(saved(_entry(5, "car", retired=True, old=("auto",)), _entry(12, "car")))

    assert _number(resolver, "auto") == 5
    assert resolver.canonical("auto") == "auto"
    assert resolver.canonical("car") == "car"


def _rows(*boxes: tuple[str, str, str]) -> pd.DataFrame:
    """Rows of (image, shape, label); a background frame has shape ``none`` and an empty label."""
    return pd.DataFrame(
        [{"image_name": image, "instance_shape": shape, "instance_label": label} for image, shape, label in boxes]
    )


def test_label_findings_locate_forbidden_ambiguous_and_unknown_boxes() -> None:
    classes = saved(
        _entry(7, "car", old=("auto",)),
        _entry(8, "bus", empty=True),
        _entry(9, "van", old=("auto",)),
        _entry(10, "tram", retired=True, old=("streetcar",), empty=True),
    )
    rows = _rows(
        ("a.jpg", "box", "car"),
        ("a.jpg", "box", "bus"),
        ("b.jpg", "box", "auto"),
        ("b.jpg", "box", "bicycle"),
        ("c.jpg", "none", ""),
        ("c.jpg", "box", "streetcar"),
    )

    findings = label_findings(rows, classes)

    assert [(issue.code, issue.row_position, issue.columns) for issue in findings] == [
        ("forbidden_class", 1, ("instance_label",)),
        ("ambiguous_class", 2, ("instance_label",)),
        ("unknown_class", 3, ("instance_label",)),
        ("forbidden_class", 5, ("instance_label",)),
    ]
    assert all(issue.severity == "error" for issue in findings)
    assert "8 'bus'" in findings[0].message
    assert "is_empty: true" in findings[0].message
    assert "7 'car'" in findings[1].message
    assert "9 'van'" in findings[1].message
    assert "bicycle" not in findings[2].message
    assert "10 'tram'" in findings[3].message


def test_each_required_class_without_a_surviving_box_is_its_own_dataset_finding() -> None:
    classes = saved(
        _entry(7, "car"),
        _entry(8, "bus", empty=True),
        _entry(9, "van"),
        _entry(10, "tram", retired=True, old=("streetcar",)),
        _entry(11, "truck"),
    )
    rows = _rows(("a.jpg", "box", "streetcar"), ("b.jpg", "none", ""), ("c.jpg", "box", "truck"))

    findings = missing_classes(rows, classes)

    assert [(issue.code, issue.row_position, issue.severity) for issue in findings] == [
        ("missing_class", None, "error"),
        ("missing_class", None, "error"),
    ]
    assert "7 'car'" in findings[0].message
    assert "9 'van'" in findings[1].message


def test_background_frames_satisfy_a_registry_where_every_class_is_empty() -> None:
    classes = saved(_entry(7, "car", empty=True), _entry(8, "bus", empty=True))

    assert missing_classes(_rows(("a.jpg", "none", ""), ("b.jpg", "none", "")), classes) == ()
