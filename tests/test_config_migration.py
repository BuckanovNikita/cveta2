"""Keep-list builder and on-disk one-step migration of a personal configuration."""

import errno
import hashlib
import os
import stat
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from cveta2.adapters.config import migration
from cveta2.adapters.config.migration import (
    PersonalMigration,
    PersonalMigrationBlockedError,
    build_migrated,
    migrate_personal_file,
)
from cveta2.adapters.config.project import load_project_config, read_config
from cveta2.adapters.config.settings import CacheConfig, CvatConfig, NetworkConfig, UploadConfig
from cveta2.domain.configuration.models import ConfigurationError
from tests.helpers import output_tree, write_config_yaml
from tests.legacy_layouts import (
    CURRENT_LAYOUTS,
    GLOBAL_AS_PERSONAL,
    OLD_LAYOUTS,
    SENTINELS,
    TEAM,
    TEAM_FILE,
    write_layout,
    write_team,
)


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


def _backup_name(suffix: str = "") -> str:
    return f"config.yaml.pre-migration{suffix}.bak"


def _old(directory: Path, **sections: object) -> Path:
    """Write an M1 file (non-empty sync_roots) with the given extra sections."""
    return write_config_yaml(
        directory / "config.yaml",
        sync_roots={"SENTINEL_PROJECT": "x"},
        cvat={"host": "https://sentinel-host.invalid", "username": "SENTINEL_LOGIN"},
        **sections,
    )


def _migrate(path: Path, selected_global: Path | None = None) -> PersonalMigration:
    result = migrate_personal_file(path, selected_global=selected_global)
    assert result is not None
    return result


def _backups(directory: Path) -> list[Path]:
    return list(directory.glob("*.bak"))


_SKIP_ROOT = pytest.mark.skipif(
    not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores directory permissions"
)


@pytest.mark.parametrize("name", sorted(OLD_LAYOUTS))
def test_a_released_layout_becomes_a_current_personal_file(tmp_path: Path, name: str) -> None:
    layout = OLD_LAYOUTS[name]
    path = write_layout(tmp_path, layout)
    original = path.read_bytes()
    team_before = (tmp_path / TEAM_FILE).read_bytes() if layout.team is not None else None

    result = _migrate(path)

    assert result.path == path.resolve()
    assert result.backup.name == _backup_name()
    assert result.backup.read_bytes() == original
    assert stat.S_IMODE(result.backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    read_config(path)
    assert CvatConfig.load(path).username == "SENTINEL_LOGIN"
    CacheConfig.load(path)
    NetworkConfig.load(path)
    UploadConfig.load(path)
    assert migrate_personal_file(path, selected_global=None) is None
    assert [backup.name for backup in _backups(tmp_path)] == [_backup_name()]
    if team_before is not None:
        assert (tmp_path / TEAM_FILE).read_bytes() == team_before
    if name in {"v0.13.0-attached", "unversioned-project-config"}:
        assert read_config(path)["global_config"] == "sentinel-team.yaml"
        assert load_project_config(path).projects["main"].id == 12
    if name == "v0.11-int-key-duplicate-cvat":
        assert CvatConfig.load(path).password == "SENTINEL_PASSWORD"


@pytest.mark.parametrize("host", ["https://team-cvat.example", "https://sentinel-host.invalid"])
def test_a_selected_global_file_attaches_the_result_and_drops_the_address(tmp_path: Path, host: str) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    team = tmp_path / TEAM_FILE
    team.write_text(TEAM.replace("https://team-cvat.example", host), encoding="utf-8")
    team_before = team.read_bytes()

    result = _migrate(path, team)

    raw = read_config(path)
    assert raw["global_config"] == str(team.resolve())
    assert raw["schema_version"] == 1
    cvat = raw["cvat"]
    assert isinstance(cvat, dict)
    assert "host" not in cvat
    assert "organization" not in cvat
    assert result.report.address_dropped is True
    assert team.read_bytes() == team_before


def test_a_missing_selected_global_file_falls_back_to_the_own_reference(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.13.0-attached"])
    _migrate(path, tmp_path / "missing.yaml")
    assert read_config(path)["global_config"] == "sentinel-team.yaml"


def test_a_usable_own_reference_is_kept_as_written(tmp_path: Path) -> None:
    path = _old(tmp_path, global_config="sentinel-team.yaml")
    write_team(tmp_path)
    _migrate(path)
    raw = read_config(path)
    assert raw["global_config"] == "sentinel-team.yaml"
    cvat = raw["cvat"]
    assert isinstance(cvat, dict)
    assert "host" not in cvat


@pytest.mark.parametrize(
    "sections",
    [
        {"global_config": "missing.yaml"},
        {"global_config": 7},
        {"project_config": ""},
        {"global_config": "~/sentinel-team.yaml"},
    ],
)
def test_an_unusable_reference_gives_a_standalone_file(tmp_path: Path, sections: dict[str, object]) -> None:
    path = _old(tmp_path, **sections)
    write_team(tmp_path)
    result = _migrate(path)
    raw = read_config(path)
    assert "schema_version" not in raw
    assert "global_config" not in raw
    cvat = raw["cvat"]
    assert isinstance(cvat, dict)
    assert cvat["host"] == "https://sentinel-host.invalid"
    assert result.report.reference_dropped is True


@_SKIP_ROOT
def test_a_reference_that_cannot_be_checked_gives_a_standalone_file(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    write_team(locked)
    path = _old(tmp_path, global_config=f"locked/{TEAM_FILE}")
    locked.chmod(0)
    try:
        result = _migrate(path)
    finally:
        locked.chmod(0o755)
    assert "global_config" not in read_config(path)
    assert result.report.reference_dropped is True


def test_a_directory_as_the_selected_global_file_gives_a_standalone_file(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    folder = tmp_path / "team-folder"
    folder.mkdir()
    result = _migrate(path, folder)
    raw = read_config(path)
    assert "schema_version" not in raw
    assert "global_config" not in raw
    assert result.report.attached is False


def test_a_directory_as_the_own_reference_gives_a_standalone_file(tmp_path: Path) -> None:
    (tmp_path / "team-folder").mkdir()
    path = _old(tmp_path, global_config="team-folder")
    result = _migrate(path)
    raw = read_config(path)
    assert "schema_version" not in raw
    assert "global_config" not in raw
    assert result.report.reference_dropped is True


def test_an_absolute_own_reference_is_kept_as_written(tmp_path: Path) -> None:
    (tmp_path / "team").mkdir()
    team = write_team(tmp_path / "team")
    path = _old(tmp_path, global_config=str(team))
    _migrate(path)
    assert read_config(path)["global_config"] == str(team)


def test_a_null_reference_counts_as_absent(tmp_path: Path) -> None:
    path = _old(tmp_path, global_config=None, project_config="sentinel-team.yaml")
    write_team(tmp_path)
    _migrate(path)
    assert read_config(path)["global_config"] == "sentinel-team.yaml"


def test_global_config_wins_when_both_reference_keys_are_present(tmp_path: Path) -> None:
    path = _old(tmp_path, global_config="sentinel-team.yaml", project_config="other.yaml")
    write_team(tmp_path)
    (tmp_path / "other.yaml").write_text(TEAM, encoding="utf-8")
    _migrate(path)
    assert read_config(path)["global_config"] == "sentinel-team.yaml"


@pytest.mark.parametrize("name", sorted(CURRENT_LAYOUTS))
def test_a_current_layout_is_never_rewritten(tmp_path: Path, name: str) -> None:
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    original = path.read_bytes()
    selected = tmp_path / "selected"
    selected.mkdir()
    assert migrate_personal_file(path, selected_global=write_team(selected)) is None
    assert path.read_bytes() == original
    assert _backups(tmp_path) == []


def test_the_selected_global_file_is_never_migrated_as_personal(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    assert migrate_personal_file(path, selected_global=path) is None
    assert path.read_bytes() == original


def test_a_read_only_file_stops_the_migration(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    path.chmod(0o444)
    with pytest.raises(PersonalMigrationBlockedError) as caught:
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "read_only_file"
    assert caught.value.path == path.resolve()
    assert str(path.resolve()) in str(caught.value)
    assert not any(sentinel in str(caught.value) for sentinel in SENTINELS)
    assert path.read_bytes() == original
    assert _backups(tmp_path) == []


@_SKIP_ROOT
def test_a_read_only_directory_stops_the_migration(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(PersonalMigrationBlockedError) as caught:
            migrate_personal_file(path, selected_global=None)
    finally:
        tmp_path.chmod(0o755)
    assert caught.value.obstacle == "read_only_directory"


def test_a_file_of_another_user_stops_the_migration(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    with (
        patch("cveta2.adapters.config.migration.os.getuid", return_value=os.getuid() + 1),
        pytest.raises(PersonalMigrationBlockedError) as caught,
    ):
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "foreign_owner"


def test_a_failed_write_stops_the_migration_and_keeps_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()

    def failing_write(_path: Path, _content: bytes) -> None:
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(migration, "write_personal_file", failing_write)
    with pytest.raises(PersonalMigrationBlockedError) as caught:
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "write_failed"
    assert "OSError" in str(caught.value)
    assert path.read_bytes() == original


def test_a_symlink_is_followed_and_kept(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    link_dir = tmp_path / "link"
    real_dir.mkdir()
    link_dir.mkdir()
    target = write_layout(real_dir, OLD_LAYOUTS["v0.1.0"])
    link = link_dir / "config.yaml"
    link.symlink_to(target)

    result = _migrate(link)

    assert link.is_symlink()
    assert result.path == target.resolve()
    assert result.backup.parent == target.resolve().parent
    assert _backups(link_dir) == []
    assert "sync_roots" not in read_config(link)


def test_an_equal_backup_is_reused_and_made_private(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    existing = tmp_path / _backup_name()
    existing.write_bytes(original)
    existing.chmod(0o644)

    result = _migrate(path)

    assert result.backup == existing.resolve()
    assert stat.S_IMODE(existing.stat().st_mode) == 0o600
    assert not (tmp_path / _backup_name("-2")).exists()


def test_an_empty_backup_is_replaced(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    existing = tmp_path / _backup_name()
    existing.write_bytes(b"")
    _migrate(path)
    assert existing.read_bytes() == original


def test_a_backup_with_other_bytes_is_kept_and_a_suffixed_one_is_written(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    existing = tmp_path / _backup_name()
    existing.write_bytes(b"other")

    result = _migrate(path)

    assert existing.read_bytes() == b"other"
    assert result.backup.name == _backup_name("-2")
    assert result.backup.read_bytes() == original


def test_an_equal_backup_further_in_the_sequence_is_reused(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    first = tmp_path / _backup_name()
    first.write_bytes(b"other")
    second = tmp_path / _backup_name("-2")
    second.write_bytes(original)
    second.chmod(0o644)

    result = _migrate(path)

    assert result.backup == second.resolve()
    assert stat.S_IMODE(second.stat().st_mode) == 0o600
    assert first.read_bytes() == b"other"
    assert sorted(backup.name for backup in _backups(tmp_path)) == [_backup_name("-2"), _backup_name()]


@pytest.mark.parametrize("kind", ["directory", "fifo"])
def test_a_directory_or_fifo_under_the_backup_name_is_left_alone(tmp_path: Path, kind: str) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    first = tmp_path / _backup_name()
    if kind == "directory":
        first.mkdir()
    else:
        os.mkfifo(first)

    result = _migrate(path)

    assert result.backup.name == _backup_name("-2")
    assert result.backup.read_bytes() == original
    assert first.is_dir() if kind == "directory" else stat.S_ISFIFO(first.lstat().st_mode)


def test_no_file_name_carries_a_hash_of_the_content(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    contents = [path.read_bytes()]
    _migrate(path)
    write_layout(tmp_path, OLD_LAYOUTS["v0.2.0"])
    contents.append(path.read_bytes())

    result = _migrate(path)

    assert result.backup.name == _backup_name("-2")
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["config.yaml", _backup_name("-2"), _backup_name()]
    digests = [hashlib.sha256(content).hexdigest() for content in contents]
    assert not any(digest[:8] in name for digest in digests for name in names)


def test_a_link_under_the_backup_name_is_never_followed(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_bytes(original)
    elsewhere.chmod(0o644)
    (tmp_path / _backup_name()).symlink_to(elsewhere)

    result = _migrate(path)

    assert result.backup.name == _backup_name("-2")
    assert result.backup.read_bytes() == original
    assert stat.S_IMODE(elsewhere.stat().st_mode) == 0o644


@_SKIP_ROOT
def test_an_unreadable_file_under_the_backup_name_is_kept(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    existing = tmp_path / _backup_name()
    existing.write_bytes(b"")
    existing.chmod(0)
    try:
        result = _migrate(path)
    finally:
        existing.chmod(0o600)
    assert existing.read_bytes() == b""
    assert result.backup.name == _backup_name("-2")
    assert result.backup.read_bytes() == original


def test_a_leftover_journal_is_reported_and_kept(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    journal = tmp_path / "config.yaml.migration.json"
    journal.write_text("{}", encoding="utf-8")
    assert _migrate(path).leftover_journal is True
    assert journal.read_text(encoding="utf-8") == "{}"


@_SKIP_ROOT
@pytest.mark.parametrize("locked", ["file", "directory"])
def test_an_unreadable_personal_file_is_left_to_the_command(tmp_path: Path, locked: str) -> None:
    directory = tmp_path / "personal"
    directory.mkdir()
    path = write_layout(directory, OLD_LAYOUTS["v0.1.0"])
    blocked = path if locked == "file" else directory
    blocked.chmod(0)
    try:
        assert migrate_personal_file(path, selected_global=None) is None
    finally:
        blocked.chmod(0o755)
    assert _backups(directory) == []


def test_a_dangling_symlink_or_a_symlink_to_a_directory_is_left_alone(tmp_path: Path) -> None:
    dangling = tmp_path / "dangling.yaml"
    dangling.symlink_to(tmp_path / "missing.yaml")
    folder = tmp_path / "folder"
    folder.mkdir()
    to_folder = tmp_path / "to-folder.yaml"
    to_folder.symlink_to(folder)

    assert migrate_personal_file(dangling, selected_global=None) is None
    assert migrate_personal_file(to_folder, selected_global=None) is None
    assert dangling.is_symlink()
    assert to_folder.is_symlink()
    assert list(tmp_path.rglob("*.bak")) == []


def _after_backup(monkeypatch: pytest.MonkeyPatch, actions: list[Callable[[Path], object]]) -> None:
    """Follow every backup write with another writer applying the next of *actions* to the file."""
    write_backup = migration._write_backup
    remaining = iter(actions)

    def interfered_backup(target: Path, content: bytes) -> Path:
        backup = write_backup(target, content)
        next(remaining)(target)
        return backup

    monkeypatch.setattr(migration, "_write_backup", interfered_backup)


def _rewrite_after_backup(monkeypatch: pytest.MonkeyPatch, texts: list[str]) -> None:
    """Follow every backup write with another writer saving the next of *texts* to the file."""

    def rewrite(text: str) -> Callable[[Path], object]:
        return lambda target: target.write_text(text, encoding="utf-8")

    _after_backup(monkeypatch, [rewrite(text) for text in texts])


def test_a_file_removed_after_the_backup_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    _after_backup(monkeypatch, [Path.unlink])
    assert migrate_personal_file(path, selected_global=None) is None
    assert not path.exists()


def _watch_directory_syncs(monkeypatch: pytest.MonkeyPatch, path: Path, error: int | None) -> list[tuple[int, bytes]]:
    """Record the inode and the personal file's bytes at every directory fsync; fail those with *error*."""
    real_fsync = os.fsync
    synced: list[tuple[int, bytes]] = []

    def fsync(descriptor: int) -> None:
        status = os.fstat(descriptor)
        if not stat.S_ISDIR(status.st_mode):
            real_fsync(descriptor)
            return
        synced.append((status.st_ino, path.read_bytes()))
        if error is not None:
            raise OSError(error, os.strerror(error))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    return synced


def test_the_backup_directory_is_synced_before_the_replace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    synced = _watch_directory_syncs(monkeypatch, path, None)
    _migrate(path)
    assert synced == [(tmp_path.stat().st_ino, original)]


def test_a_directory_that_cannot_be_synced_here_does_not_stop_the_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    _watch_directory_syncs(monkeypatch, path, errno.EINVAL)
    assert "sync_roots" not in read_config(_migrate(path).path)


def test_a_failed_directory_sync_stops_the_migration_and_keeps_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()
    _watch_directory_syncs(monkeypatch, path, errno.EIO)
    with pytest.raises(PersonalMigrationBlockedError) as caught:
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "write_failed"
    assert path.read_bytes() == original


def test_a_file_rewritten_meanwhile_to_a_current_layout_is_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    current = CURRENT_LAYOUTS["standalone-connection-only"].personal
    _rewrite_after_backup(monkeypatch, [current])
    assert migrate_personal_file(path, selected_global=None) is None
    assert path.read_text(encoding="utf-8") == current


def test_a_file_that_keeps_changing_stops_the_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    first, second = OLD_LAYOUTS["v0.2.0"].personal, OLD_LAYOUTS["v0.11.0"].personal
    _rewrite_after_backup(monkeypatch, [first, second, first])
    with pytest.raises(PersonalMigrationBlockedError) as caught:
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "changing"


def test_a_file_that_becomes_current_on_the_last_read_is_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    current = CURRENT_LAYOUTS["standalone-connection-only"].personal
    _rewrite_after_backup(monkeypatch, [OLD_LAYOUTS["v0.2.0"].personal, OLD_LAYOUTS["v0.11.0"].personal, current])
    assert migrate_personal_file(path, selected_global=None) is None
    assert path.read_text(encoding="utf-8") == current


def test_a_failed_backup_stops_the_migration_and_keeps_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    original = path.read_bytes()

    def failing_backup(_target: Path, _content: bytes) -> Path:
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(migration, "_write_backup", failing_backup)
    with pytest.raises(PersonalMigrationBlockedError) as caught:
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "write_failed"
    assert path.read_bytes() == original


def _folders_team(directory: Path) -> Path:
    """Write the team file with one shared cache folder into *directory*."""
    path = directory / TEAM_FILE
    path.write_text(TEAM + "cache_folders: [/mnt/disk01/cveta2-cache]\n", encoding="utf-8")
    return path


def _current(directory: Path, **extra: str) -> Path:
    """Write a current attached personal file with the given sections, each as YAML text."""
    path = directory / "config.yaml"
    lines = [
        "schema_version: 1",
        f"global_config: {TEAM_FILE}",
        "cvat: {username: SENTINEL_LOGIN, password: SENTINEL_PASSWORD}",
        *(f"{name}: {text}" for name, text in extra.items()),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_m3_removes_cache_sections_when_the_referenced_global_lists_folders(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    path = _current(
        tmp_path,
        cache="{images_root: /sentinel-root/images}",
        image_cache="{p: /sentinel-root/p}",
        overrides="{projects: {}}",
        network="{s3_workers: 8}",
        upload="{images_per_job: 50}",
    )
    original = path.read_bytes()
    result = migrate_personal_file(path, selected_global=None)
    assert result is not None
    assert result.report.cache_paths_removed is True
    assert result.report.cache_cleanup is True
    raw = read_config(path)
    assert "cache" not in raw
    assert "image_cache" not in raw
    expected = {k: v for k, v in yaml.safe_load(original).items() if k not in ("cache", "image_cache")}
    assert raw == expected
    assert list(raw) == list(expected)
    assert result.backup.read_bytes() == original
    assert stat.S_IMODE(result.backup.stat().st_mode) == 0o600


def test_m3_runs_when_the_flag_selects_the_referenced_file(tmp_path: Path) -> None:
    team = _folders_team(tmp_path)
    path = _current(tmp_path, cache="{images_root: /sentinel-root/images}")
    assert migrate_personal_file(path, selected_global=team) is not None


def test_m3_does_nothing_when_another_global_file_is_selected(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    path = _current(tmp_path, cache="{images_root: /sentinel-root/images}")
    before = path.read_bytes()
    assert migrate_personal_file(path, selected_global=_folders_team(other)) is None
    assert path.read_bytes() == before
    assert _backups(tmp_path) == []


def test_m3_ignores_empty_cache_sections(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    path = _current(tmp_path, cache="{images_root: ''}", image_cache="{}")
    assert migrate_personal_file(path, selected_global=None) is None


def test_m3_does_nothing_when_the_global_file_does_not_load(tmp_path: Path) -> None:
    (tmp_path / TEAM_FILE).write_text("cache_folders: [\n", encoding="utf-8")
    path = _current(tmp_path, cache="{images_root: /sentinel-root/images}")
    assert migrate_personal_file(path, selected_global=None) is None


def test_m3_leaves_a_personal_file_with_a_yaml_error_alone(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    path = tmp_path / "config.yaml"
    path.write_bytes(b"schema_version: 1\nglobal_config: sentinel-team.yaml\ncache: [\n")
    assert migrate_personal_file(path, selected_global=None) is None
    assert _backups(tmp_path) == []


_ATTACHED = f"schema_version: 1\nglobal_config: {TEAM_FILE}\n"
_CREDENTIALS = "cvat: {username: SENTINEL_LOGIN, password: SENTINEL_PASSWORD}\n"
_CACHE_PATH = "cache: {images_root: /sentinel-root/images}\n"
# Current personal files the strict reader refuses; each meets every other condition of the cache cleanup.
_REFUSED_BY_THE_STRICT_READER = {
    "duplicated-cvat-section": _ATTACHED + _CREDENTIALS + "cvat: {username: SENTINEL_LOGIN}\n" + _CACHE_PATH,
    "duplicated-password": (
        _ATTACHED + "cvat: {username: SENTINEL_LOGIN, password: SENTINEL_PASSWORD, password: other}\n" + _CACHE_PATH
    ),
    "int-key-in-image-cache-with-a-cache-path": (
        _ATTACHED + _CREDENTIALS + "image_cache: {2024: /sentinel-root/x}\n" + _CACHE_PATH
    ),
    "int-key-in-image-cache-only": _ATTACHED + _CREDENTIALS + "image_cache: {2024: /sentinel-root/x}\n",
    "int-key-at-the-top-level": _ATTACHED + _CREDENTIALS + "2024: x\n" + _CACHE_PATH,
    "duplicated-global-config": "global_config: other.yaml\n" + _ATTACHED + _CREDENTIALS + _CACHE_PATH,
    "merge-key": (
        _ATTACHED + _CREDENTIALS + "defaults: &defaults {images_root: /sentinel-root/images}\ncache: {<<: *defaults}\n"
    ),
    "recursive-alias": (
        _ATTACHED + _CREDENTIALS + "cache: &cache {images_root: /sentinel-root/images, again: *cache}\n"
    ),
}


@pytest.mark.parametrize("name", sorted(_REFUSED_BY_THE_STRICT_READER))
def test_m3_leaves_a_current_file_the_strict_reader_refuses_alone(tmp_path: Path, name: str) -> None:
    _folders_team(tmp_path)
    path = tmp_path / "config.yaml"
    path.write_text(_REFUSED_BY_THE_STRICT_READER[name], encoding="utf-8")
    before = path.read_bytes()
    assert migrate_personal_file(path, selected_global=None) is None
    assert path.read_bytes() == before
    assert _backups(tmp_path) == []
    with pytest.raises(ConfigurationError):
        read_config(path)


def test_m3_reads_the_global_file_only_when_the_personal_file_holds_a_cache_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = _folders_team(tmp_path)
    path = _current(tmp_path)
    read: list[Path] = []

    def recording_read(target: Path, *, missing_ok: bool = False) -> dict[str, object]:
        read.append(target)
        return read_config(target, missing_ok=missing_ok)

    monkeypatch.setattr(migration, "read_config", recording_read)
    assert migrate_personal_file(path, selected_global=None) is None
    assert read == []
    path.write_text(path.read_text(encoding="utf-8") + _CACHE_PATH, encoding="utf-8")
    assert migrate_personal_file(path, selected_global=None) is not None
    assert read == [team]


@pytest.mark.parametrize("name", GLOBAL_AS_PERSONAL)
def test_m3_never_migrates_a_global_shaped_file(tmp_path: Path, name: str) -> None:
    team = _folders_team(tmp_path)
    path = write_layout(tmp_path, CURRENT_LAYOUTS[name])
    assert migrate_personal_file(path, selected_global=team) is None


def test_m3_never_touches_cache_directories_on_disk(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    old = tmp_path / "old"
    old.mkdir()
    (old / "x.jpg").write_bytes(b"x")
    path = _current(tmp_path, cache=f"{{images_root: {old}}}")
    before = output_tree(old)
    assert migrate_personal_file(path, selected_global=None) is not None
    assert output_tree(old) == before


def test_m3_second_run_changes_nothing(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    path = _current(tmp_path, cache="{images_root: /sentinel-root/images}")
    assert migrate_personal_file(path, selected_global=None) is not None
    assert migrate_personal_file(path, selected_global=None) is None
    assert len(_backups(tmp_path)) == 1


@_SKIP_ROOT
def test_m3_write_obstacle_is_marked_cache_cleanup(tmp_path: Path) -> None:
    _folders_team(tmp_path)
    path = _current(tmp_path, cache="{images_root: /sentinel-root/images}")
    path.chmod(0o444)
    with pytest.raises(PersonalMigrationBlockedError) as caught:
        migrate_personal_file(path, selected_global=None)
    assert caught.value.obstacle == "read_only_file"
    assert caught.value.cache_cleanup is True


def test_keep_list_drops_cache_roots_when_attached_global_lists_folders() -> None:
    migrated = build_migrated(_raw("v0.2.0"), global_config="team.yaml", drop_cache_roots=True)
    assert "cache" not in migrated.document
    assert "cache" not in migrated.report.kept
    assert migrated.report.cache_paths_removed is True


def test_keep_list_keeps_cache_roots_for_a_global_without_folders() -> None:
    migrated = build_migrated(_raw("v0.2.0"), global_config="team.yaml")
    assert migrated.document["cache"] == {"images_root": "/sentinel-root/images", "tasks_root": "/sentinel-root/tasks"}
    assert migrated.report.cache_paths_removed is False


@pytest.mark.parametrize(
    ("team_text", "kept"),
    [(TEAM + "cache_folders: [/mnt/disk01/cveta2-cache]\n", False), (TEAM, True), ("cvat: [\n", True)],
)
def test_old_file_attached_to_a_selected_global_file(
    tmp_path: Path,
    team_text: str,
    kept: bool,  # noqa: FBT001 - pytest parameter
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.2.0"])
    team = tmp_path / "selected.yaml"
    team.write_text(team_text, encoding="utf-8")
    migrate_personal_file(path, selected_global=team)
    assert ("cache" in read_config(path)) is kept
