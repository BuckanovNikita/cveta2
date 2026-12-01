"""Portable managed definitions and fetch-time evidence."""

import re
from typing import Any

import pytest
import yaml

from cveta2.adapters.files.managed_yaml import parse_metadata, parse_snapshot
from cveta2.domain.managed.metadata import ManagedDatasetError

DEFINITION = """\
format: cveta2-managed
schema_version: 1
clearml: {project: Quality/Steel, dataset: defects, output_uri: s3://results/steel}
api_url: https://registry.example/classes
sources:
  - {type: s3-csv, uri: s3://annotations/steel.csv}
  - {type: cvat-project, project_id: 7}
images: {local_root: [/offline/mirror-a, /offline/mirror-b]}
"""


def test_managed_definition_preserves_source_order_and_registry_keys() -> None:
    text = DEFINITION + 'classes: {"-1": {name: "Нет дефектов", is_empty: true}, "0": {name: Кромка, is_empty: false}}'
    definition = parse_metadata(text)

    assert parse_metadata(text.encode("utf-8")) == definition
    assert [source.identity for source in definition.sources] == [
        ("s3-csv", "s3://annotations/steel.csv"),
        ("cvat-project", 7),
    ]
    assert definition.clearml.output_uri == "s3://results/steel"
    assert definition.images.local_root == ["/offline/mirror-a", "/offline/mirror-b"]
    assert definition.classes is not None
    assert definition.classes["-1"].name == "Нет дефектов"
    assert definition.classes["0"].is_empty is False
    assert "classes" not in parse_metadata(DEFINITION).model_dump()
    assert parse_metadata(DEFINITION + "classes: {}").model_dump()["classes"] == {}


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ("schema_version: 1", "schema_version: true", "schema_version"),
        ("schema_version: 1", "schema_version: 2", "schema_version"),
        ("format: cveta2-managed", "format: standalone", "format"),
        ("cvat-project, project_id: 7", "cvat-project, project_id: false", "project_id"),
        ("s3-csv, uri: s3://annotations/steel.csv", "cvat-project, project_id: 7", "sources"),
        ("s3://annotations/steel.csv", "s3://annotations/", "uri"),
        ("s3://annotations/steel.csv", "'s3://annotations/steel.csv?token=redacted'", "uri"),
        ("https://registry.example/classes", "file:///registry", "api_url"),
        ("s3://results/steel", "s3://user:secret@results/steel", "output_uri"),
        ("[/offline/mirror-a, /offline/mirror-b]", "[relative]", "local_root"),
        ("images: {local_root:", "images: {roots:", "images"),
    ],
)
def test_invalid_definition_reports_field_without_credentials(old: str, new: str, field: str) -> None:
    with pytest.raises(ManagedDatasetError, match=field) as info:
        parse_metadata(DEFINITION.replace(old, new), "/draft/dataset.yaml")
    assert "/draft/dataset.yaml" in str(info.value)
    assert "secret" not in str(info.value)


@pytest.mark.parametrize(
    "classes",
    [
        "null",
        "{0: {name: Label, is_empty: true}}",
        '{"x": {name: Label, is_empty: true}}',
        '{"0": {name: Label, is_empty: "false"}}',
        '{"0": {name: Label, is_empty: true, is_empty: false}}',
    ],
)
def test_ambiguous_frozen_classes_fail_with_location(classes: str) -> None:
    with pytest.raises(ManagedDatasetError, match=r"/local/dataset.yaml.*(classes|line)"):
        parse_metadata(DEFINITION + f"classes: {classes}", "/local/dataset.yaml")


@pytest.mark.parametrize("text", [b"\xff", "x: [", "x: &x [*x]", "!!python/name:sys.exit"])
def test_malformed_yaml_rejected(text: str | bytes) -> None:
    with pytest.raises(ManagedDatasetError, match=r"dataset\.yaml"):
        parse_metadata(text)


def test_class_name_cannot_map_to_two_registry_numbers() -> None:
    classes = 'classes: {"2": {name: steel, is_empty: false}, "3": {name: steel, is_empty: false}}'
    with pytest.raises(ManagedDatasetError, match="Duplicate class name"):
        parse_metadata(DEFINITION + classes)


def snapshot() -> dict[str, Any]:
    stamp = "2026-12-01T10:00:00Z"
    job = {
        "job_id": 321,
        "start_frame": 0,
        "stop_frame": 9,
        "type": "annotation",
        "stage": "acceptance",
        "state": "completed",
        "updated_at": stamp,
    }
    task = {"task_id": 19, "status": "completed", "outcome": "read", "updated_at": stamp, "jobs": [job]}
    cvat = {
        "type": "cvat-project",
        "project_id": 7,
        "host": "https://cvat.example",
        "organization": None,
        "labels_digest": "labels",
        "ignored_task_ids": [],
        "tasks": [task],
    }
    s3 = {"type": "s3-csv", "uri": "s3://annotations/steel.csv", "etag": "opaque"}
    csv_candidate = {
        "image_name": "steel.jpg",
        "source_index": 0,
        "task_id": None,
        "outcome": "live",
        "digest": "csv",
        "winner": False,
    }
    cvat_candidate = {
        "image_name": "steel.jpg",
        "source_index": 1,
        "task_id": 19,
        "outcome": "deleted",
        "digest": "deleted",
        "winner": True,
    }
    return {
        "format": "cveta2-managed-snapshot",
        "schema_version": 1,
        "observed_at": stamp,
        "expected_parent": None,
        "sources": [s3, cvat],
        "candidates": [csv_candidate, cvat_candidate],
        "extended": {
            "raw": False,
            "save_tasks": False,
            "archives": [
                "extended/obsolete.csv.tar.gz",
                "extended/in_progress.csv.tar.gz",
                "extended/deleted.csv.tar.gz",
            ],
        },
    }


def test_snapshot_round_trip_preserves_opaque_identity_and_deletion_winner() -> None:
    data = snapshot()
    result = parse_snapshot(yaml.safe_dump(data))
    assert result.model_dump(mode="json", exclude_unset=True) == data
    assert [source.identity for source in result.sources] == [
        ("s3-csv", "s3://annotations/steel.csv"),
        ("cvat-project", 7),
    ]
    assert result.candidates[1].outcome == "deleted"


@pytest.mark.parametrize(
    ("path", "replacement", "message"),
    [
        (("sources", 1, "tasks", 0, "jobs", 0, "start_frame"), 12, "frame range"),
        (("sources", 1, "tasks", 0, "outcome"), "no-data", "task"),
        (("sources", 1, "ignored_task_ids"), [19], "ignored"),
        (("candidates", 1, "source_index"), 2, "source"),
        (("candidates", 1, "task_id"), 78, "task"),
        (("candidates", 0, "winner"), True, "winner"),
        (("candidates", 1, "winner"), False, "winner"),
        (("candidates", 0, "task_id"), 22, "winner"),
    ],
)
def test_snapshot_rejects_inconsistent_evidence(path: tuple[str | int, ...], replacement: object, message: str) -> None:
    data = snapshot()
    target: Any = data
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = replacement
    with pytest.raises(ManagedDatasetError, match=re.compile(message, re.IGNORECASE)):
        parse_snapshot(yaml.safe_dump(data))


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("sources", "source identity"),
        ("tasks", "task ID"),
        ("jobs", "job ID"),
        ("ignored_task_ids", "ignored task"),
        ("candidates", "candidate"),
    ],
)
def test_repeated_inventory_identity_rejected(field: str, message: str) -> None:
    data = snapshot()
    project = data["sources"][1]
    lists = {
        "sources": data["sources"],
        "tasks": project["tasks"],
        "jobs": project["tasks"][0]["jobs"],
        "ignored_task_ids": project["ignored_task_ids"],
        "candidates": data["candidates"],
    }
    records = lists[field]
    if field == "ignored_task_ids":
        records.append(4)
    records.append(records[0])
    with pytest.raises(ManagedDatasetError, match=message):
        parse_snapshot(yaml.safe_dump(data))


def test_tied_csv_task_candidates_resolve_by_source_order() -> None:
    data = snapshot()
    early, late = data["candidates"]
    early.update(task_id=19, winner=True)
    late["winner"] = False
    result = parse_snapshot(yaml.safe_dump(data))
    assert result.candidates[0].winner
    early["winner"] = False
    late["winner"] = True
    with pytest.raises(ManagedDatasetError, match="winner"):
        parse_snapshot(yaml.safe_dump(data))


@pytest.mark.parametrize("legacy_field", ["frames", "candidates"])
def test_inventory_format_rejects_per_image_fields(legacy_field: str) -> None:
    data = snapshot()
    data["schema_version"] = 2
    if legacy_field == "frames":
        del data["candidates"]
        data["sources"][1]["tasks"][0]["frames"] = []
    with pytest.raises(ManagedDatasetError, match=legacy_field):
        parse_snapshot(yaml.safe_dump(data))
