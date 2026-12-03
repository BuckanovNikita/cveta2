"""Portable managed definitions and fetch-time evidence."""

from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING, Any

import pytest

from cveta2.adapters.files.managed_yaml import parse_metadata, parse_snapshot
from cveta2.domain.managed.metadata import ManagedDatasetError
from tests.managed.layout import save_fetch

if TYPE_CHECKING:
    from pathlib import Path

    from cveta2.domain.managed.snapshot import FetchSnapshot

DEFINITION = """\
format: cveta2-managed
schema_version: 2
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
        ("schema_version: 2", "schema_version: true", "schema_version"),
        ("schema_version: 2", "schema_version: 3", "schema_version"),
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
        "type": "annotation",
        "start_frame": 0,
        "stop_frame": 9,
        "stage": "acceptance",
        "state": "completed",
        "updated_at": stamp,
    }
    task = {"task_id": 19, "status": "completed", "updated_at": stamp, "outcome": "read", "jobs": [job]}
    cvat = {
        "type": "cvat-project",
        "project_id": 7,
        "host": "https://cvat.example",
        "organization": None,
        "ignored_task_ids": [],
        "tasks": [task],
    }
    s3 = {"type": "s3-csv", "uri": "s3://annotations/steel.csv", "etag": "opaque"}
    return {
        "format": "cveta2-managed-snapshot",
        "schema_version": 4,
        "observed_at": stamp,
        "expected_parent": None,
        "sources": [s3, cvat],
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


def parse(directory: Path, data: dict[str, Any]) -> FetchSnapshot:
    save_fetch(directory, data)
    return parse_snapshot((directory / "snapshot.yaml").read_bytes(), (directory / "tasks.csv").read_bytes())


def test_snapshot_round_trip_preserves_opaque_object_identity(tmp_path: Path) -> None:
    data = snapshot()
    result = parse(tmp_path, data)
    assert result.model_dump(mode="json", exclude_unset=True) == data
    assert [source.identity for source in result.sources] == [
        ("s3-csv", "s3://annotations/steel.csv"),
        ("cvat-project", 7),
    ]


@pytest.mark.parametrize(
    ("path", "replacement", "message"),
    [
        (("sources", 1, "tasks", 0, "jobs", 0, "start_frame"), 12, r"row 2: .*(frame range|start_frame|stop_frame)"),
        (("sources", 1, "ignored_task_ids"), [19], "ignored"),
        (("observed_at",), "yesterday", "observed_at"),
        (("schema_version",), "4", "schema_version"),
        (("schema_version",), 3, "schema_version"),
        (("candidates",), [], "candidates"),
        (("sources", 1, "labels_digest"), "labels", "labels_digest"),
    ],
    ids=(
        "reversed-frame-range",
        "ignored-task-read",
        "observed-at-not-timestamp",
        "schema-version-text",
        "schema-version-retired",
        "unknown-field",
        "unknown-source-field",
    ),
)
def test_snapshot_rejects_inconsistent_evidence(
    tmp_path: Path, path: tuple[str | int, ...], replacement: object, message: str
) -> None:
    data = snapshot()
    target: Any = data
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = replacement
    with pytest.raises(ManagedDatasetError, match=re.compile(message, re.IGNORECASE)):
        parse(tmp_path, data)


def second_project(task_id: int, job_id: int) -> dict[str, Any]:
    """Return another project on the same CVAT server holding one task with one job."""
    project: dict[str, Any] = copy.deepcopy(snapshot()["sources"][1])
    project["project_id"] = 8
    project["tasks"][0]["task_id"] = task_id
    project["tasks"][0]["jobs"][0]["job_id"] = job_id
    return project


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("sources", "source identity"),
        ("tasks", "task ID"),
        ("jobs", "job_id on one CVAT server"),
        ("ignored_task_ids", "ignored task"),
    ],
)
def test_repeated_inventory_identity_rejected(tmp_path: Path, field: str, message: str) -> None:
    data = snapshot()
    sources = data["sources"]
    if field == "sources":
        sources.append(sources[0])
    elif field == "tasks":
        sources.append(second_project(19, 322))
    elif field == "jobs":
        sources.append(second_project(20, 321))
    else:
        sources[1]["ignored_task_ids"] = [4, 4]
    with pytest.raises(ManagedDatasetError, match=message):
        parse(tmp_path, data)
