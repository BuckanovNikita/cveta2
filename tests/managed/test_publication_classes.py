"""Saved class expectations in the publication preview and publish use cases.

The services have no class API port, so a preview that passes here made zero
registry calls; the staged payload is still read back by offline verification.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pandas as pd
import pytest
import yaml

from cveta2 import CSV_COLUMNS
from cveta2.adapters.files.managed import verify_version
from cveta2.adapters.files.managed_archives import PARTITION_ARCHIVES, write_extended_csv
from cveta2.adapters.files.managed_publication import read_publication_draft, write_publication_preview
from cveta2.adapters.files.managed_publish_state import LocalPublishState
from cveta2.application.ports.managed_progress import silent_phase
from cveta2.application.ports.managed_publication import PublicationServices, PublishServices
from cveta2.application.use_cases.managed_publication import preview_publication, publish_dataset
from cveta2.domain.managed.publication import ManagedPublicationError, MediaLookup, PublicationMedia
from cveta2.domain.verification.models import MediaInspection, MediaRowFact
from tests.managed.layout import save_classes, save_fetch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cveta2.domain.bundle.models import Publication
    from cveta2.domain.managed.publication import ManagedPublicationPreview, PendingPublication, PublicationDraft

_SOURCE = {"type": "s3-csv", "uri": "s3://bucket/annotations.csv"}
_CAR = {"id": 41, "number": 7, "name": "car", "threshold": 0.5}
_BUS = {"id": 42, "number": 8, "name": "bus", "threshold": 0.5}


def _row(
    image: str, split: str, label: str = "", box: tuple[float, float, float, float] | None = None
) -> dict[str, Any]:
    left, top, right, bottom = box or (None, None, None, None)
    return {
        "image_name": image,
        "image_width": 40,
        "image_height": 40,
        "instance_shape": "box" if label else "none",
        "instance_label": label,
        "bbox_x_tl": left,
        "bbox_y_tl": top,
        "bbox_x_br": right,
        "bbox_y_br": bottom,
        "split": split,
    }


def _draft(directory: Path, rows: list[dict[str, Any]], *, empty: tuple[int, ...] = (8,)) -> Path:
    directory.mkdir()
    definition = {
        "format": "cveta2-managed",
        "schema_version": 2,
        "clearml": {"project": "Roads", "dataset": "vehicles"},
        "api_url": "https://registry.example/classes",
        "sources": [_SOURCE],
        "images": {"local_root": []},
    }
    (directory / "dataset.yaml").write_text(yaml.safe_dump(definition), encoding="utf-8")
    save_fetch(
        directory,
        {
            "format": "cveta2-managed-snapshot",
            "schema_version": 4,
            "observed_at": "2026-01-01T00:00:00Z",
            "expected_parent": None,
            "sources": [{**_SOURCE, "etag": "v1"}],
            "extended": {"raw": False, "save_tasks": False, "archives": list(PARTITION_ARCHIVES)},
        },
    )
    save_classes(directory, [_CAR, _BUS], empty=empty)
    pd.DataFrame(rows).to_csv(directory / "dataset.csv", index=False)
    for archive in PARTITION_ARCHIVES:
        write_extended_csv(directory, archive, pd.DataFrame(columns=CSV_COLUMNS))
    return directory


def _inspect(_directory: Path, draft: PublicationDraft, _caches: object) -> PublicationMedia:
    """Every referenced image is a readable 40x40 JPEG in the project cache."""
    paths = tuple(f"/cache/{name}" for name in draft.annotations["image_name"])
    facts = tuple(
        MediaRowFact(position, canonical_path=path, size=(40, 40), image_format="JPEG")
        for position, path in enumerate(paths)
    )
    return PublicationMedia(MediaInspection(facts), paths, ())


@dataclass(frozen=True)
class _Media:
    """Media sources that sync nothing and find every referenced image."""

    directory: Path
    draft: PublicationDraft

    def look(self) -> MediaLookup:
        """Nothing is missing."""
        return MediaLookup(images=0, lacking=0, needs_listing=0)

    def sync(self) -> None:
        """Nothing to sync."""

    def inspect(self) -> PublicationMedia:
        return _inspect(self.directory, self.draft, ())


def _services() -> PublicationServices:
    return PublicationServices(
        read_draft=read_publication_draft,
        read_parent=lambda _destination, _expected: None,
        media_sources=lambda directory, draft: nullcontext(_Media(directory, draft)),
        matching_roots=lambda _clean, _projects: [],
        write_preview=write_publication_preview,
        phase=silent_phase,
    )


def _preview(directory: Path) -> ManagedPublicationPreview:
    return preview_publication(directory, directory.with_name("review"), _services())


def _codes(preview: ManagedPublicationPreview) -> list[tuple[str, int | None]]:
    assert preview.validation is not None
    return [
        (issue.code, issue.row_position)
        for issue in preview.validation.issues
        if issue.code in {"forbidden_class", "missing_class", "ambiguous_class", "unknown_class"}
    ]


def _publish(directory: Path) -> list[PendingPublication]:
    """Publish through the use case and return every ClearML create request it made."""
    created: list[PendingPublication] = []

    def upload(_payload: Path, intent: PendingPublication, record: Callable[[str | None], None]) -> Publication:
        created.append(intent)
        record("child")
        pytest.fail("A blocked publication must not create a ClearML version")

    def review(directory: Path, output: Path, *, force_resplit: bool) -> ManagedPublicationPreview:
        return preview_publication(directory, output, _services(), force_resplit=force_resplit)

    services = PublishServices(LocalPublishState(), review, lambda *_: None, upload, silent_phase)
    with pytest.raises(ManagedPublicationError):
        publish_dataset(directory, services)
    return created


def test_a_car_box_satisfies_the_saved_expectations(tmp_path: Path) -> None:
    directory = _draft(tmp_path / "draft", [_row("train.jpg", "train", "car", (2, 2, 12, 12)), _row("val.jpg", "val")])

    preview = _preview(directory)

    assert preview.ready, preview.blockers
    assert _codes(preview) == []
    assert preview.preview_directory is not None
    assert (preview.preview_directory / "classes.yaml").read_bytes() == (directory / "classes.yaml").read_bytes()


def test_a_bus_box_without_a_car_reports_both_and_creates_no_version(tmp_path: Path) -> None:
    directory = _draft(tmp_path / "draft", [_row("other.jpg", "train", "bus", (2, 2, 12, 12)), _row("val.jpg", "val")])

    preview = _preview(directory)

    assert not preview.ready
    assert _codes(preview) == [("missing_class", None), ("forbidden_class", 0)]
    assert preview.changes.quarantined_images == ("other.jpg",)
    assert any("marks is_empty: true: 1." in blocker for blocker in preview.blockers)
    assert any("class 7 'car'" in blocker for blocker in preview.blockers)
    assert _publish(directory) == []


@pytest.mark.parametrize("independent", [False, True])
def test_the_only_car_and_a_bus_on_one_image_are_both_reported_and_both_reviewed(
    tmp_path: Path, *, independent: bool
) -> None:
    rows = [
        _row("road.jpg", "train", "car", (2, 2, 12, 12)),
        _row("road.jpg", "train", "bus", (20, 20, 30, 30)),
        _row("val.jpg", "val"),
    ]
    if independent:
        rows.insert(2, _row("road.jpg", "train", "car", (14, 2, 6, 12)))
    directory = _draft(tmp_path / "draft", rows)

    preview = _preview(directory)

    assert not preview.ready
    assert ("forbidden_class", 1) in _codes(preview)
    assert ("missing_class", None) in _codes(preview)
    assert preview.changes.quarantined_images == ("road.jpg",)
    review = pd.read_csv(preview.errors_csv)
    shapes = review[review["instance_shape"].eq("box")]
    assert sorted(shapes["instance_label"]) == ["bus", "car"]
    bus = shapes[shapes["instance_label"].eq("bus")].iloc[0]
    assert bus["issue_state"] == "new"
    assert "class 8 'bus'" in bus["issue_text"]
    if independent:
        assert preview.validation is not None
        assert any(issue.row_position == 2 and issue.code == "invalid_box_area" for issue in preview.validation.issues)
    assert any("marks is_empty: true: 1." in blocker for blocker in preview.blockers)
    assert any("class 7 'car'" in blocker for blocker in preview.blockers)
    assert _publish(directory) == []


def test_quarantining_the_only_image_of_a_required_class_reports_it_missing(tmp_path: Path) -> None:
    directory = _draft(
        tmp_path / "draft",
        [
            _row("train.jpg", "train", "car", (2, 2, 12, 12)),
            _row("train.jpg", "train", "car", (14, 2, 6, 12)),
            _row("val.jpg", "val"),
        ],
    )

    preview = _preview(directory)

    assert _codes(preview) == [("missing_class", None)]
    assert preview.changes.quarantined_images == ("train.jpg",)
    report = json.loads(preview.report_path.read_text(encoding="utf-8"))
    missing = [issue for issue in report["issues"] if issue["code"] == "missing_class"]
    assert [issue["row_position"] for issue in missing] == [None]
    assert "class 7 'car'" in missing[0]["message"]


def test_each_missing_class_is_its_own_error_naming_number_and_name(tmp_path: Path) -> None:
    directory = _draft(tmp_path / "draft", [_row("train.jpg", "train"), _row("val.jpg", "val")], empty=())

    preview = _preview(directory)

    assert _codes(preview) == [("missing_class", None), ("missing_class", None)]
    assert preview.validation is not None
    messages = [issue.message for issue in preview.validation.issues if issue.code == "missing_class"]
    assert "class 7 'car'" in messages[0]
    assert "class 8 'bus'" in messages[1]
    assert [blocker for blocker in preview.blockers if "classes.yaml requires" in blocker] == messages


def test_a_background_only_dataset_meets_expectations_when_every_class_is_empty(tmp_path: Path) -> None:
    directory = _draft(tmp_path / "draft", [_row("train.jpg", "train"), _row("val.jpg", "val")], empty=(7, 8))

    preview = _preview(directory)

    assert _codes(preview) == []
    assert not any("classes.yaml" in blocker for blocker in preview.blockers)


def test_a_historical_label_is_published_as_the_current_name_and_ambiguity_goes_to_review(tmp_path: Path) -> None:
    directory = _draft(
        tmp_path / "draft",
        [
            _row("train.jpg", "train", "auto", (2, 2, 12, 12)),
            _row("ambiguous.jpg", "train", "vehicle", (2, 2, 12, 12)),
            _row("unknown.jpg", "train", "bicycle", (2, 2, 12, 12)),
            _row("val.jpg", "val"),
        ],
    )
    classes = yaml.safe_load((directory / "classes.yaml").read_text(encoding="utf-8"))
    classes["classes"][0]["old_names"] = ["auto", "vehicle"]
    classes["classes"][1]["old_names"] = ["vehicle"]
    (directory / "classes.yaml").write_text(yaml.safe_dump(classes), encoding="utf-8")
    reviewed = (directory / "classes.yaml").read_bytes()

    preview = _preview(directory)

    assert preview.ready, preview.blockers
    assert _codes(preview) == [("ambiguous_class", 1), ("unknown_class", 2)]
    assert preview.changes.quarantined_images == ("ambiguous.jpg", "unknown.jpg")
    assert preview.autofixes == 1
    assert preview.preview_directory is not None
    published = pd.read_csv(preview.preview_directory / "dataset.csv", keep_default_na=False)
    assert list(published["instance_label"]) == ["car", ""]
    assert (preview.preview_directory / "classes.yaml").read_bytes() == reviewed


_ONLY_CAR = (2, 2, 30, 30)


@pytest.mark.parametrize(
    ("siblings", "missing"),
    [
        pytest.param([_ONLY_CAR], [], id="exact-duplicate-row"),
        pytest.param([(2.1, 2, 30, 30)], [], id="high-iou-duplicate"),
        pytest.param([(-2, 2, 12, 12)], [], id="clipped-overflow"),
        pytest.param([(14, 2, 6, 12)], ["class 7 'car'"], id="malformed-sibling"),
    ],
)
def test_offline_verify_and_publication_count_the_same_surviving_boxes(
    tmp_path: Path, siblings: list[tuple[float, float, float, float]], missing: list[str]
) -> None:
    rows = [_row("train.jpg", "train", "car", _ONLY_CAR)]
    rows += [_row("train.jpg", "train", "car", box) for box in siblings]
    directory = _draft(tmp_path / "draft", [*rows, _row("val.jpg", "val")])

    offline = verify_version(directory)
    preview = _preview(directory)

    assert preview.validation is not None
    published = [issue.message for issue in preview.validation.issues if issue.code == "missing_class"]
    local = [issue.message for issue in offline.findings if issue.code == "missing_class"]
    assert local == published
    assert [name for name in missing if any(name in message for message in local)] == missing
    assert len(local) == len(missing)
