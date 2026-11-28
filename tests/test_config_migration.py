"""Keep-list builder for the one-step migration of a personal configuration."""

import pytest
import yaml

from cveta2.adapters.config.migration import build_migrated
from tests.legacy_layouts import OLD_LAYOUTS


def _raw(name: str) -> dict[object, object]:
    loaded = yaml.safe_load(OLD_LAYOUTS[name].personal)
    assert isinstance(loaded, dict)
    return loaded


def test_standalone_result_keeps_connection_and_machine_settings_only() -> None:
    migrated = build_migrated(_raw("v0.2.0"), global_config=None)
    assert migrated.document == {
        "cvat": {
            "host": "https://sentinel-host.invalid",
            "organization": "SENTINEL_ORG",
            "username": "SENTINEL_LOGIN",
            "password": "SENTINEL_PASSWORD",
            "request_timeout": 300,
        },
        "cache": {"images_root": "/sentinel-root/images", "tasks_root": "/sentinel-root/tasks"},
        "network": {"s3_workers": 8, "cvat_workers": 2, "retry_attempts": 5, "retry_max_wait": 30.0},
        "upload": {"images_per_job": 100, "image_quality": 90},
    }
    report = migrated.report
    assert report.attached is False
    assert report.kept == ("cvat", "cache", "network", "upload")
    assert report.dropped == (
        ("sync_roots", 1),
        ("ignore", 1),
        ("clearml", 2),
        ("image_cache", 1),
        ("cache.projects", 1),
    )
    assert (report.unknown, report.invalid, report.address_dropped, report.reference_dropped) == (0, (), False, False)


def test_attached_result_drops_the_personal_address() -> None:
    migrated = build_migrated(_raw("v0.1.0"), global_config="sentinel-team.yaml")
    assert list(migrated.document)[:2] == ["schema_version", "global_config"]
    assert migrated.document["schema_version"] == 1
    assert migrated.document["global_config"] == "sentinel-team.yaml"
    assert migrated.document["cvat"] == {"username": "SENTINEL_LOGIN", "password": "SENTINEL_PASSWORD"}
    assert migrated.report.attached is True
    assert migrated.report.address_dropped is True


def test_a_rejected_kept_value_is_dropped_and_listed() -> None:
    migrated = build_migrated(_raw("v0.1.0"), global_config=None)
    assert migrated.document["upload"] == {"images_per_job": 100}
    assert migrated.report.invalid == ("upload.image_quality",)


@pytest.mark.parametrize(
    ("raw", "invalid"),
    [
        ({"cvat": {"request_timeout": -1}}, ("cvat.request_timeout",)),
        ({"cvat": {"request_timeout": float("inf")}}, ("cvat.request_timeout",)),
        ({"network": {"retry_attempts": 1, "s3_workers": 0}}, ("network.s3_workers", "network.retry_attempts")),
        ({"network": 5}, ("network",)),
        ({"cvat": ["SENTINEL_LOGIN"]}, ("cvat",)),
        ({"cache": {"images_root": 7}}, ("cache.images_root",)),
        ({"cache": {"images_root": ["a"], "tasks_root": True}}, ("cache.images_root", "cache.tasks_root")),
    ],
)
def test_invalid_kept_values_and_non_mapping_sections_are_dropped(
    raw: dict[object, object], invalid: tuple[str, ...]
) -> None:
    migrated = build_migrated(raw, global_config=None)
    assert migrated.report.invalid == invalid
    assert migrated.document == {}


def test_empty_values_are_not_written_and_an_empty_address_is_not_reported() -> None:
    raw: dict[object, object] = {
        "cvat": {"host": "", "organization": "", "username": "a", "password": None},
        "cache": {"images_root": "", "tasks_root": None},
        "upload": {},
    }
    migrated = build_migrated(raw, global_config="team.yaml")
    assert migrated.document == {"schema_version": 1, "global_config": "team.yaml", "cvat": {"username": "a"}}
    assert migrated.report.address_dropped is False
    assert migrated.report.invalid == ()


def test_unknown_keys_and_non_string_keys_are_counted_never_named() -> None:
    raw: dict[object, object] = {
        "cvat": {"username": "a", "sentinel_setting": 1},
        "cache": {"images_root": "/x", "sentinel_cache": 2},
        "sentinel_section": {},
        2024: "/sentinel-root/x",
        "image_cache": {2024: "/sentinel-root/x"},
    }
    migrated = build_migrated(raw, global_config=None)
    assert migrated.report.unknown == 4
    assert migrated.report.dropped == (("image_cache", 1),)
    assert migrated.document == {"cvat": {"username": "a"}, "cache": {"images_root": "/x"}}


def test_an_unused_reference_is_reported_for_a_standalone_result() -> None:
    migrated = build_migrated({"global_config": "missing.yaml", "cvat": {"username": "a"}}, global_config=None)
    assert migrated.report.reference_dropped is True
    assert "global_config" not in migrated.document
    assert build_migrated({"global_config": None}, global_config=None).report.reference_dropped is False
