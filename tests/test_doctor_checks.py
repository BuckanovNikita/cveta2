"""Tests for individual check functions in cveta2/commands/doctor.py."""

import os
import pwd
import stat
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from cveta2.adapters.config.settings import (
    CacheConfig,
    CacheProjectSettings,
    CvatConfig,
    ImageCacheConfig,
)
from cveta2.adapters.s3.diagnostics import check_aws_credentials
from cveta2.interfaces.commands.doctor import (
    _FOLDER_DEPTH_LIMIT,
    _check_one,
    _log_broken_summary,
    _scan_group,
    _scan_permissions,
    check_cache_permissions,
    check_config,
    collect_cache_roots,
    run_doctor,
)
from tests.helpers import write_config_yaml, write_split_config_yaml

_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")

# ---------------------------------------------------------------------------
# check_config
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cfg", "cache_dir", "expected"),
    [
        (CvatConfig(host="https://cvat.ai", username="u", password="p"), None, True),
        (CvatConfig(host="", username="u", password="p"), None, False),
        (CvatConfig(host="https://cvat.ai"), None, False),
        # A missing image cache directory only warns.
        (CvatConfig(host="https://cvat.ai", username="u", password="p"), "nope", True),
        (CvatConfig(host="https://cvat.ai", username="u", password="p"), "ok", True),
    ],
    ids=["env-fallback", "empty-host", "no-credentials", "bad-cache", "good-cache"],
)
def test_check_config(tmp_path: Path, cfg: CvatConfig, cache_dir: str | None, *, expected: bool) -> None:
    (tmp_path / "ok").mkdir()
    ic_cfg = ImageCacheConfig(projects={"proj": tmp_path / cache_dir} if cache_dir else {})
    with (
        patch(
            "cveta2.interfaces.commands.doctor.get_config_path",
            return_value=Path("/nonexistent"),
        ),
        patch("cveta2.interfaces.commands.doctor.CvatConfig.load", return_value=cfg),
        patch(
            "cveta2.adapters.config.settings.ImageCacheConfig.load",
            return_value=ic_cfg,
        ),
    ):
        assert check_config() is expected


def test_check_config_without_personal_file_uses_shared_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = write_config_yaml(tmp_path / "projects.yaml", schema_version=1, cvat={"host": "https://shared.example"})
    personal = tmp_path / "missing-personal.yaml"
    monkeypatch.setenv("CVETA2_CONFIG", str(personal))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(shared))
    monkeypatch.delenv("CVAT_HOST", raising=False)
    monkeypatch.delenv("CVAT_ORGANIZATION", raising=False)
    monkeypatch.setenv("CVAT_USERNAME", "user")
    monkeypatch.setenv("CVAT_PASSWORD", "password")

    assert check_config() is True
    assert not personal.exists()


# ---------------------------------------------------------------------------
# check_aws_credentials
# ---------------------------------------------------------------------------


def test_check_aws_no_boto3() -> None:
    with patch.dict("sys.modules", {"boto3": None}):
        assert check_aws_credentials() is False


@pytest.mark.parametrize(
    ("access_key", "expected"),
    [(None, False), ("", False), ("AKIAIOSFODNN7EXAMPLE", True)],
    ids=["no-credentials", "empty-access-key", "valid"],
)
def test_check_aws_credentials(access_key: str | None, *, expected: bool) -> None:
    mock_session = MagicMock()
    mock_session.profile_name = "default"
    mock_session.region_name = "us-east-1"
    if access_key is None:
        mock_session.get_credentials.return_value = None
    else:
        creds = mock_session.get_credentials.return_value
        creds.get_frozen_credentials.return_value = SimpleNamespace(access_key=access_key)
    mock_boto3 = MagicMock()
    mock_boto3.Session.return_value = mock_session
    with patch.dict("sys.modules", {"boto3": mock_boto3}):
        assert check_aws_credentials() is expected


# ---------------------------------------------------------------------------
# _scan_permissions
# ---------------------------------------------------------------------------


def test_scan_permissions_reports_files_and_dirs(tmp_path: Path) -> None:
    f = tmp_path / "secret.jpg"
    f.write_text("data", encoding="utf-8")
    f.chmod(0o600)  # no group read
    d = tmp_path / "subdir"
    d.mkdir()
    d.chmod(0o740)  # group read but no group exec

    result = _scan_permissions(tmp_path)

    assert f in [p for p, _ in result.broken_files]
    assert d in [p for p, _ in result.broken_dirs]


def test_scan_permissions_fix_repairs_whole_tree(tmp_path: Path) -> None:
    sub = tmp_path / "project_1" / "images"
    sub.mkdir(parents=True)
    img = sub / "a.jpg"
    img.write_text("data", encoding="utf-8")
    img.chmod(0o600)
    sub.chmod(0o700)
    (tmp_path / "project_1").chmod(0o700)
    tmp_path.chmod(0o700)

    result = _scan_permissions(tmp_path, fix=True)

    assert result.broken_dirs == []
    assert result.broken_files == []
    assert result.fixed == 4
    assert stat.S_IMODE(sub.stat().st_mode) == 0o770
    assert stat.S_IMODE(img.stat().st_mode) == 0o660
    assert _scan_permissions(tmp_path).broken_dirs == []


@pytest.mark.skipif(os.getuid() == 0, reason="root ignores directory permissions")
def test_scan_permissions_unreadable_subdir_is_reported(tmp_path: Path, capture_logs: list[str]) -> None:
    """A directory we cannot list is still named, and its subtree is flagged."""
    tmp_path.chmod(0o775)
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(0o000)
    try:
        result = _scan_permissions(tmp_path)
        broken_paths = [p for p, _ in result.broken_dirs]
        assert blocked in broken_paths
        assert any("blocked" in m for m in capture_logs)
    finally:
        blocked.chmod(0o700)


# ---------------------------------------------------------------------------
# collect_cache_roots
# ---------------------------------------------------------------------------


def _make_dirs(*paths: Path) -> None:
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)


def test_collect_cache_roots_covers_every_configured_location(tmp_path: Path) -> None:
    images = tmp_path / "images"
    tasks = tmp_path / "tasks"
    explicit = tmp_path / "explicit"
    per_project = tmp_path / "per-project"
    default_base = tmp_path / "xdg" / "cveta2"
    _make_dirs(images, tasks, explicit, per_project, default_base)

    with (
        patch(
            "cveta2.interfaces.commands.doctor.ImageCacheConfig.load",
            return_value=ImageCacheConfig(projects={"proj": explicit}),
        ),
        patch(
            "cveta2.interfaces.commands.doctor.CacheConfig.load",
            return_value=CacheConfig(
                images_root=images,
                tasks_root=tasks,
                projects={"other": CacheProjectSettings(images_root=per_project)},
            ),
        ),
        patch(
            "cveta2.interfaces.commands.doctor.default_cache_base",
            return_value=default_base,
        ),
    ):
        roots = collect_cache_roots()

    assert set(roots.values()) == {explicit, images, tasks, per_project, default_base}


def test_collect_cache_roots_skips_missing_and_nested(tmp_path: Path) -> None:
    images = tmp_path / "images"
    nested = images / "proj"
    _make_dirs(nested)

    with (
        patch(
            "cveta2.interfaces.commands.doctor.ImageCacheConfig.load",
            return_value=ImageCacheConfig(projects={"proj": nested, "gone": tmp_path / "nope"}),
        ),
        patch(
            "cveta2.interfaces.commands.doctor.CacheConfig.load",
            return_value=CacheConfig(images_root=images),
        ),
        patch(
            "cveta2.interfaces.commands.doctor.default_cache_base",
            return_value=tmp_path / "missing-base",
        ),
    ):
        roots = collect_cache_roots()

    assert list(roots.values()) == [images]


# ---------------------------------------------------------------------------
# check_cache_permissions
# ---------------------------------------------------------------------------


def test_check_cache_permissions_no_roots_is_ok() -> None:
    with patch("cveta2.interfaces.commands.doctor.collect_cache_roots", return_value={}):
        assert check_cache_permissions() is True


def test_check_cache_permissions_fixes_owned_paths(tmp_path: Path) -> None:
    img = tmp_path / "a.jpg"
    img.write_text("data", encoding="utf-8")
    img.chmod(0o600)
    tmp_path.chmod(0o770)

    with patch(
        "cveta2.interfaces.commands.doctor.collect_cache_roots",
        return_value={"cache.images_root": tmp_path},
    ):
        assert check_cache_permissions(fix=True) is True

    assert stat.S_IMODE(img.stat().st_mode) == 0o660


def test_check_cache_permissions_lists_users_that_must_run_doctor(tmp_path: Path, capture_logs: list[str]) -> None:
    """Paths owned by someone else are reported, naming every other owner.

    Creating a file owned by another user needs root, so the *current* user
    is made the foreign one by moving ``getuid`` away from the file's owner.
    """
    img = tmp_path / "a.jpg"
    img.write_text("data", encoding="utf-8")
    img.chmod(0o600)
    tmp_path.chmod(0o770)
    real_owner = pwd.getpwuid(os.getuid()).pw_name

    with (
        patch(
            "cveta2.interfaces.commands.doctor.collect_cache_roots",
            return_value={"cache.images_root": tmp_path},
        ),
        patch("cveta2.interfaces.commands.doctor.os.getuid", return_value=os.getuid() + 1),
    ):
        assert check_cache_permissions(fix=True) is False

    assert stat.S_IMODE(img.stat().st_mode) == 0o600
    assert any(real_owner in m and "doctor --cache" in m for m in capture_logs)


def test_check_cache_permissions_reports_own_unfixable_paths(tmp_path: Path, capture_logs: list[str]) -> None:
    """A chmod that fails leaves the path broken instead of claiming success."""
    img = tmp_path / "a.jpg"
    img.write_text("data", encoding="utf-8")
    img.chmod(0o600)
    tmp_path.chmod(0o770)

    with (
        patch(
            "cveta2.interfaces.commands.doctor.collect_cache_roots",
            return_value={"cache.images_root": tmp_path},
        ),
        patch.object(Path, "chmod", side_effect=OSError("read-only file system")),
    ):
        assert check_cache_permissions(fix=True) is False

    assert any("read-only file system" in m for m in capture_logs)


# ---------------------------------------------------------------------------
# _check_one
# ---------------------------------------------------------------------------


def test_check_one_stat_failure_silently_skips() -> None:
    out: list[tuple[Path, str]] = []
    _check_one(Path("/nonexistent/path/file.txt"), is_dir=False, out=out)
    assert out == []


@pytest.mark.parametrize(
    ("is_dir", "mode", "broken"),
    [
        (False, 0o600, True),
        (False, 0o640, True),
        (False, 0o660, False),
        (True, 0o750, True),
        (True, 0o775, False),
    ],
)
def test_check_one_requires_group_access(tmp_path: Path, mode: int, *, is_dir: bool, broken: bool) -> None:
    path = tmp_path / "entry"
    if is_dir:
        path.mkdir()
    else:
        path.write_text("x", encoding="utf-8")
    path.chmod(mode)
    out: list[tuple[Path, str]] = []
    _check_one(path, is_dir=is_dir, out=out)
    assert [p for p, _ in out] == ([path] if broken else [])


# ---------------------------------------------------------------------------
# _log_broken_summary
# ---------------------------------------------------------------------------


def test_log_broken_summary_counts_owners_and_truncates(tmp_path: Path, capture_logs: list[str]) -> None:
    items: list[tuple[Path, str]] = []
    for i in range(15):
        f = tmp_path / f"f{i}.txt"
        f.write_text("x", encoding="utf-8")
        f.chmod(0o600)
        items.append((f, "bob"))

    _log_broken_summary("proj", tmp_path, [], items)

    assert any("15 file(s)" in m and "bob (15 items)" in m for m in capture_logs)
    assert any("… and 5 more" in m for m in capture_logs)


def test_aws_sdk_failure_is_translated_at_adapter_boundary() -> None:
    from botocore.exceptions import NoCredentialsError

    from cveta2.adapters.s3.diagnostics import check_aws_credentials
    from cveta2.domain.errors import Cveta2Error

    with (
        patch("boto3.Session", side_effect=NoCredentialsError()),
        pytest.raises(Cveta2Error, match="Unable to locate credentials"),
    ):
        check_aws_credentials()


def test_cache_permission_repair_leaves_per_user_prompt_history_alone() -> None:
    from cveta2.composition.files import default_cache_base
    from cveta2.interfaces.commands.interactive._history import history_for

    previous_umask = os.umask(0o022)
    try:
        history = history_for("cvat-host")
        history.store_string("https://cvat.example")
        shared_entry = default_cache_base() / "tasks" / "entry.json"
        shared_entry.parent.mkdir(parents=True)
        shared_entry.write_text("{}", encoding="utf-8")
    finally:
        os.umask(previous_umask)
    history_file = Path(os.fsdecode(history.filename))
    history_modes = (stat.S_IMODE(history_file.stat().st_mode), stat.S_IMODE(history_file.parent.stat().st_mode))

    assert check_cache_permissions(fix=True) is True

    assert stat.S_IMODE(shared_entry.stat().st_mode) & 0o060 == 0o060
    assert (stat.S_IMODE(history_file.stat().st_mode), stat.S_IMODE(history_file.parent.stat().st_mode)) == (
        history_modes
    )
    assert history_modes[0] & 0o020 == 0
    assert check_cache_permissions(fix=False) is True


# ---------------------------------------------------------------------------
# shared cache folders
# ---------------------------------------------------------------------------


def _with_folders(personal: Path, folders: list[Path], **sections: object) -> Path:
    """Write a personal file with CVAT credentials whose global file lists *folders*."""
    return write_split_config_yaml(
        personal,
        project_ids={"proj": 5},
        global_sections={"cache_folders": [str(folder) for folder in folders]},
        cvat={"username": "u", "password": "p"},
        **sections,
    )


@_SKIP_ROOT
def test_doctor_reports_each_folder_state(
    tmp_path: Path, isolated_config_path: Path, capture_info_logs: list[str]
) -> None:
    ok, ro, missing, file = tmp_path / "ok", tmp_path / "ro", tmp_path / "missing", tmp_path / "file"
    ok.mkdir()
    ro.mkdir()
    ro.chmod(0o555)
    file.write_bytes(b"x")
    _with_folders(isolated_config_path, [ok, ro, missing, file])
    assert check_config() is True
    lines = {
        root: [m for m in capture_info_logs if m.startswith(f"cache_folders: {root} — ")]
        for root in (ok, ro, missing, file)
    }
    assert [len(found) for found in lines.values()] == [1, 1, 1, 1]
    assert lines[ok][0].endswith("OK")
    assert lines[ro][0].endswith("только чтение")
    assert lines[missing][0].endswith("нет каталога")
    assert lines[file][0].endswith("это не каталог")


def test_doctor_required_checks_fail_only_when_no_folder_is_usable(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
) -> None:
    (tmp_path / "a").mkdir()
    _with_folders(isolated_config_path, [tmp_path / "a", tmp_path / "gone"])
    assert check_config() is True
    assert not any("ни один общий каталог кэша" in m for m in capture_logs)
    _with_folders(isolated_config_path, [tmp_path / "gone", tmp_path / "also-gone"])
    assert check_config() is False
    assert any("ни один общий каталог кэша" in m for m in capture_logs)


def test_doctor_reports_that_legacy_personal_cache_paths_need_migration(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
) -> None:
    root = tmp_path / "cache"
    root.mkdir()
    _with_folders(isolated_config_path, [root])
    write_config_yaml(
        isolated_config_path,
        schema_version=1,
        global_config=str(isolated_config_path.with_name("config-projects.yaml")),
        cvat={"username": "u", "password": "p"},
        cache={"images_root": "/sentinel-root/images"},
    )
    original = isolated_config_path.read_bytes()

    with (
        patch("cveta2.interfaces.commands.doctor.check_aws_credentials", return_value=True),
        patch("cveta2.interfaces.commands.doctor.check_clearml_configuration", return_value=True),
        pytest.raises(SystemExit) as exited,
    ):
        run_doctor()

    assert exited.value.code == 1
    assert any("cveta2 setup" in message for message in capture_logs)
    assert all("/sentinel-root" not in message for message in capture_logs)
    assert isolated_config_path.read_bytes() == original


def test_doctor_cache_scans_every_folder_and_the_personal_cache_base(
    tmp_path: Path, isolated_config_path: Path
) -> None:
    personal_root = tmp_path / "personal"
    cache_base = tmp_path / "xdg-cache" / "cveta2"
    _make_dirs(tmp_path / "a", tmp_path / "b", personal_root, cache_base)
    _with_folders(
        isolated_config_path,
        [tmp_path / "a", tmp_path / "b", tmp_path / "gone"],
        cache={"images_root": str(personal_root)},
    )
    roots = collect_cache_roots(isolated_config_path)
    assert list(roots) == ["cache_folders[0]", "cache_folders[1]", "cache_dir"]
    assert list(roots.values()) == [tmp_path / "a", tmp_path / "b", cache_base]


def test_doctor_cache_reports_lost_setgid(tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "a"
    root.mkdir()
    root.chmod(0o2775)
    (root / "sub").mkdir()
    (root / "sub").chmod(0o775)
    _with_folders(isolated_config_path, [root])
    assert _scan_group(root) == (0, 1)
    check_cache_permissions()
    assert any("cache_folders[0]" in m and "setgid" in m for m in capture_logs)


def test_doctor_cache_fix_never_chmods_through_a_symlink_in_a_folder(
    tmp_path: Path, isolated_config_path: Path
) -> None:
    root = tmp_path / "a"
    root.mkdir()
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    secret.chmod(0o600)
    (root / "x.jpg").symlink_to(secret)
    _with_folders(isolated_config_path, [root])
    check_cache_permissions(fix=True)
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600


def test_doctor_cache_fix_never_chmods_through_a_symlink_in_a_folder_inside_the_cache_base(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
) -> None:
    cache_base = tmp_path / "xdg-cache" / "cveta2"
    root = cache_base / "shared"
    root.mkdir(parents=True)
    root.chmod(0o2775)
    (root / "sub").mkdir()
    (root / "sub").chmod(0o775)
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    secret.chmod(0o600)
    (root / "x.jpg").symlink_to(secret)
    _with_folders(isolated_config_path, [root])
    assert collect_cache_roots(isolated_config_path) == {"cache_dir": cache_base, "cache_folders[0]": root}
    check_cache_permissions(fix=True)
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert any("cache_folders[0]" in m and "setgid" in m for m in capture_logs)


def test_doctor_cache_drops_a_root_nested_in_a_folder(tmp_path: Path, isolated_config_path: Path) -> None:
    outer = tmp_path / "a"
    cache_home = tmp_path / "xdg-cache"
    _make_dirs(outer / "b", cache_home / "cveta2")
    # The configuration refuses a folder written inside another one; a link can still lead into one.
    alias = tmp_path / "alias"
    alias.symlink_to(outer / "b", target_is_directory=True)
    _with_folders(isolated_config_path, [outer, alias, cache_home])
    assert collect_cache_roots(isolated_config_path) == {"cache_folders[0]": outer, "cache_folders[2]": cache_home}


def _after_status_read(monkeypatch: pytest.MonkeyPatch, actions: dict[str, Callable[[], None]]) -> list[str]:
    """Run one of *actions* once, right after the walk has read the status of the entry it is named for.

    Both ways a walk can look at an entry without following a link are
    hooked: ``os.lstat`` of a path and ``os.stat`` beside a directory
    descriptor.  The returned list names the entry whose read ran an action.
    """
    done: list[str] = []
    real_lstat, real_stat = os.lstat, os.stat

    def act(path: str | Path) -> None:
        name = Path(path).name
        if not done and name in actions:
            done.append(name)
            actions[name]()

    def lstat(path: str | Path, *, dir_fd: int | None = None) -> os.stat_result:
        status = real_lstat(path, dir_fd=dir_fd)
        act(path)
        return status

    def stat_(path: str | Path | int, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> os.stat_result:
        status = real_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        if not follow_symlinks and not isinstance(path, int):
            act(path)
        return status

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "stat", stat_)
    # The stand-in takes the same keywords, so the platform still counts as one with directory descriptors.
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {stat_})
    monkeypatch.setattr(os, "supports_follow_symlinks", os.supports_follow_symlinks | {stat_})
    return done


@pytest.mark.parametrize("replacement", ["symlink", "hard-link"])
def test_scan_permissions_fix_never_follows_a_path_replaced_after_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replacement: str
) -> None:
    root = tmp_path / "a"
    root.mkdir()
    root.chmod(0o2775)
    entry = root / "x.jpg"
    entry.write_bytes(b"x")
    entry.chmod(0o600)
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    secret.chmod(0o600)

    def replace() -> None:
        # Another group member replaces the path right after the check has looked at it.
        entry.unlink()
        if replacement == "symlink":
            entry.symlink_to(secret)
        else:
            entry.hardlink_to(secret)

    with monkeypatch.context() as patched:
        replaced = _after_status_read(patched, {"x.jpg": replace})
        result = _scan_permissions(root, fix=True, skip_symlinks=True)
    assert replaced == ["x.jpg"]
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert result.fixed == 0
    assert [path for path, _ in result.broken_files] == [entry]


def _folder_with_two_levels(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Build a folder with the levels ``a`` and ``b`` and, outside it, a private directory with a private file."""
    root = tmp_path / "folder"
    for level, name in (("a", "x.jpg"), ("b", "y.jpg")):
        (root / level).mkdir(parents=True)
        (root / level).chmod(0o2775)
        (root / level / name).write_bytes(b"image")
        (root / level / name).chmod(0o664)
    root.chmod(0o2775)
    outside = tmp_path / "home" / ".config" / "cveta2"
    outside.mkdir(parents=True)
    outside.chmod(0o700)
    secret = outside / "config.yaml"
    secret.write_bytes(b"password")
    secret.chmod(0o600)
    return root, outside, secret


def _swap_for_a_link(level: Path, outside: Path) -> Callable[[], None]:
    """Return what another group member does: move *level* away and put a link to *outside* in its place."""

    def swap() -> None:
        level.rename(level.with_name(f"{level.name}.moved"))
        level.symlink_to(outside, target_is_directory=True)

    return swap


def test_scan_permissions_fix_never_follows_a_level_swapped_during_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, outside, secret = _folder_with_two_levels(tmp_path)
    # Whichever level is walked first, the other one is swapped while its turn has not come.
    actions = {"x.jpg": _swap_for_a_link(root / "b", outside), "y.jpg": _swap_for_a_link(root / "a", outside)}

    with monkeypatch.context() as patched:
        swapped = _after_status_read(patched, actions)
        result = _scan_permissions(root, fix=True, skip_symlinks=True)

    assert len(swapped) == 1
    assert sum(level.is_symlink() for level in (root / "a", root / "b")) == 1
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert stat.S_IMODE(outside.stat().st_mode) == 0o700
    assert result.fixed == 0
    assert result.broken == []


def test_scan_permissions_fix_never_repairs_or_enters_a_level_swapped_right_after_it_was_examined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    root, outside, secret = _folder_with_two_levels(tmp_path)
    level = root / "b"
    # The level lacks group access, so the repair is due the moment it has been examined.
    level.chmod(0o700)

    with monkeypatch.context() as patched:
        swapped = _after_status_read(patched, {"b": _swap_for_a_link(level, outside)})
        result = _scan_permissions(root, fix=True, skip_symlinks=True)

    assert swapped == ["b"]
    assert level.is_symlink()
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert stat.S_IMODE(outside.stat().st_mode) == 0o700
    assert result.fixed == 0
    assert [path for path, _ in result.broken] == [level]
    assert len([m for m in capture_logs if "cannot set permissions" in m and str(level) in m]) == 1
    assert len([m for m in capture_logs if "cannot read" in m and str(level) in m]) == 1


def test_scan_group_never_counts_through_a_level_swapped_during_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, outside, _secret = _folder_with_two_levels(tmp_path)
    (outside / "plain").mkdir()
    (outside / "plain").chmod(0o755)
    actions = {"x.jpg": _swap_for_a_link(root / "b", outside), "y.jpg": _swap_for_a_link(root / "a", outside)}

    with monkeypatch.context() as patched:
        swapped = _after_status_read(patched, actions)
        counted = _scan_group(root)

    assert len(swapped) == 1
    # The directories outside the folder have no setgid bit: none of them is counted.
    assert counted == (0, 0)


def test_scan_permissions_fix_never_enters_a_folder_root_swapped_for_a_link(tmp_path: Path) -> None:
    _root, outside, secret = _folder_with_two_levels(tmp_path)
    # The caller resolved the root; a link in its place was put there afterwards.
    root = tmp_path / "swapped"
    root.symlink_to(outside, target_is_directory=True)

    result = _scan_permissions(root, fix=True, skip_symlinks=True)

    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert stat.S_IMODE(outside.stat().st_mode) == 0o700
    assert result.fixed == 0
    assert _scan_group(root) == (0, 0)


@_SKIP_ROOT
def test_scan_permissions_names_a_folder_level_it_cannot_list(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "a"
    blocked = root / "images" / "blocked"
    blocked.mkdir(parents=True)
    for directory in (root, root / "images"):
        directory.chmod(0o2775)
    blocked.chmod(0o000)
    try:
        result = _scan_permissions(root, skip_symlinks=True)
    finally:
        blocked.chmod(0o700)
    assert [path for path, _ in result.broken_dirs] == [blocked]
    assert len([m for m in capture_logs if "cannot read" in m and str(blocked) in m]) == 1


def test_scan_permissions_stops_at_the_depth_limit_inside_a_folder(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "a"
    root.mkdir()
    root.chmod(0o2775)
    level = root
    for _ in range(_FOLDER_DEPTH_LIMIT + 2):
        level /= "d"
        level.mkdir()
        level.chmod(0o2775)
    (level / "deep.jpg").write_bytes(b"x")
    (level / "deep.jpg").chmod(0o600)

    result = _scan_permissions(root, skip_symlinks=True)

    assert result.broken == []
    assert len([m for m in capture_logs if "cannot read" in m and "not checked" in m]) == 1


def test_scan_permissions_skips_an_excluded_directory_inside_a_folder(tmp_path: Path) -> None:
    root = tmp_path / "a"
    history = root / "prompt_history"
    history.mkdir(parents=True)
    root.chmod(0o2775)
    history.chmod(0o700)
    (history / "answers").write_bytes(b"private")
    (history / "answers").chmod(0o600)

    result = _scan_permissions(root, fix=True, excluded=frozenset({history}), skip_symlinks=True)

    assert result.fixed == 0
    assert result.broken == []
    assert stat.S_IMODE(history.stat().st_mode) == 0o700
    assert stat.S_IMODE((history / "answers").stat().st_mode) == 0o600


def test_scan_permissions_walks_a_folder_by_path_without_directory_descriptors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "a"
    root.mkdir()
    root.chmod(0o2775)
    entry = root / "x.jpg"
    entry.write_bytes(b"x")
    entry.chmod(0o600)
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    secret.chmod(0o600)
    (root / "link.jpg").symlink_to(secret)
    monkeypatch.setattr(os, "supports_dir_fd", set())

    result = _scan_permissions(root, fix=True, skip_symlinks=True)

    assert result.fixed == 1
    assert stat.S_IMODE(entry.stat().st_mode) == 0o660
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert _scan_group(root) == (0, 0)


def test_log_broken_summary_survives_a_path_that_is_gone(tmp_path: Path, capture_logs: list[str]) -> None:
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "absent")
    gone = tmp_path / "gone"

    _log_broken_summary("proj", tmp_path, [(gone, "bob")], [(dangling, "bob")])

    assert any("1 dir(s) and 1 file(s)" in m for m in capture_logs)
    assert len([m for m in capture_logs if str(gone) in m or str(dangling) in m]) == 2


def test_scan_permissions_fix_repairs_own_paths_in_a_folder(tmp_path: Path) -> None:
    root = tmp_path / "a"
    root.mkdir()
    root.chmod(0o2775)
    entry = root / "x.jpg"
    entry.write_bytes(b"x")
    entry.chmod(0o600)
    sub = root / "sub"
    sub.mkdir()
    sub.chmod(0o700)
    result = _scan_permissions(root, fix=True, skip_symlinks=True)
    assert result.fixed == 2
    assert result.broken == []
    assert stat.S_IMODE(entry.stat().st_mode) == 0o660
    assert stat.S_IMODE(sub.stat().st_mode) & 0o777 == 0o770
