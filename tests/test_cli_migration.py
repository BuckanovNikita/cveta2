"""The CLI pre-flight: an old personal file is migrated before every command."""

import json
import os
import stat
from pathlib import Path
from typing import cast

import pytest

from cveta2.adapters.config.project import read_config
from cveta2.interfaces.cli import CliApp
from tests.helpers import csv_row, detach_to_environment, write_dataset_csv, write_split_config_yaml
from tests.legacy_layouts import (
    CURRENT_LAYOUTS,
    GLOBAL_AS_PERSONAL,
    ODD_KEYS_ONLY,
    OLD_LAYOUTS,
    SENTINELS,
    TEAM,
    TEAM_FILE,
    write_layout,
    write_team,
)

_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")


def _summaries(messages: list[str], path: Path) -> list[str]:
    return [m for m in messages if str(path.resolve()) in m and "sync_roots" in m]


def test_setup_list_migrates_an_old_file_first_and_prints_one_summary(
    tmp_path: Path, capture_logs: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    CliApp().run(["setup", "--list"])
    assert len(_summaries(capture_logs, path)) == 1
    assert "upload.image_quality" in _summaries(capture_logs, path)[0]
    assert "sync_roots" not in read_config(path)
    assert [p.name for p in tmp_path.glob("config.yaml.pre-migration*.bak")] == ["config.yaml.pre-migration.bak"]
    assert "cvat.username" in capsys.readouterr().out
    CliApp().run(["setup", "--list"])
    assert len(_summaries(capture_logs, path)) == 1
    assert not any(sentinel in message for message in capture_logs for sentinel in SENTINELS)


def test_an_environment_selected_global_file_attaches_the_migrated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    team = write_team(tmp_path)
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    CliApp().run(["setup", "--list"])
    raw = read_config(path)
    assert raw["global_config"] == str(team.resolve())
    assert "host" not in cast("dict[str, object]", raw["cvat"])
    assert "cvat.host" in _summaries(capture_logs, path)[0]
    assert team.read_text(encoding="utf-8") == TEAM


def test_a_blocked_migration_stops_fetch_with_exit_code_1(tmp_path: Path) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    path.chmod(0o444)
    before = path.read_bytes()
    with pytest.raises(SystemExit) as caught:
        CliApp().run(["fetch", "-o", str(tmp_path / "out")])
    assert isinstance(caught.value.code, str)  # sys.exit(message) exits with status 1
    assert str(path.resolve()) in caught.value.code
    assert not any(sentinel in caught.value.code for sentinel in SENTINELS)
    assert path.read_bytes() == before
    assert not (tmp_path / "out").exists()


def test_a_blocked_migration_stops_dataset_prepare_with_exit_code_2(tmp_path: Path, capture_logs: list[str]) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    path.chmod(0o444)
    with pytest.raises(SystemExit) as caught:
        CliApp().run(
            [
                "dataset",
                "prepare",
                "ds",
                str(tmp_path / "t.csv"),
                "--source",
                str(tmp_path / "src"),
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
    assert caught.value.code == 2
    assert any(str(path.resolve()) in message for message in capture_logs)


def test_a_blocked_migration_only_warns_in_merge(tmp_path: Path, capture_logs: list[str]) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    path.chmod(0o444)
    old = write_dataset_csv(tmp_path / "old.csv", [csv_row("a.jpg")])
    new = write_dataset_csv(tmp_path / "new.csv", [csv_row("b.jpg")])
    CliApp().run(["merge", "--old", str(old), "--new", str(new), "-o", str(tmp_path / "merged.csv")])
    assert (tmp_path / "merged.csv").exists()
    warnings = [m for m in capture_logs if str(path.resolve()) in m]
    assert len(warnings) == 1
    assert not any(sentinel in warnings[0] for sentinel in SENTINELS)


@pytest.mark.parametrize("command", ["verify", "upload-dataset"])
def test_a_blocked_migration_only_warns_in_verify_and_upload_dataset(
    tmp_path: Path, capture_logs: list[str], command: str
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    path.chmod(0o444)
    before = path.read_bytes()
    if command == "verify":
        unreadable = tmp_path / "input.csv"
        unreadable.write_text('a,b\n"unterminated,b\n', encoding="utf-8")
        argv = ["verify", str(unreadable)]
    else:
        argv = ["upload-dataset", str(tmp_path / "not-a-bundle")]
    with pytest.raises(SystemExit) as caught:
        CliApp().run(argv)
    assert caught.value.code == 2  # the command's own input error; the migration stop exits with its message
    warnings = [m for m in capture_logs if str(path.resolve()) in m]
    assert len(warnings) == 1
    assert not any(sentinel in warnings[0] for sentinel in SENTINELS)
    assert path.read_bytes() == before


def test_json_stdout_stays_parseable_when_a_migration_runs(
    tmp_path: Path, capture_logs: list[str], capfd: pytest.CaptureFixture[str]
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    team = write_team(tmp_path)
    CliApp().run(["dataset", "list", "--json", "--global-config", str(team)])
    # `dataset --json` writes to the real descriptor 1, so the descriptor-level capture reads it.
    assert json.loads(capfd.readouterr().out) == []
    assert len(_summaries(capture_logs, path)) == 1
    assert read_config(path)["global_config"] == str(team.resolve())


# ADR 0004: a value under every per-project section; `sync_roots`, `ignore`, `cache.projects`,
# `image_cache` and `clearml` come from "v0.1.0", `projects` and `datasets` are appended here.
_EVERY_SECTION = OLD_LAYOUTS["v0.1.0"].personal + (
    "projects:\n  SENTINEL_PROJECT: {id: 1, sync_root: s3://bucket/sentinel-root}\n"
    "datasets:\n  SENTINEL_PROJECT: {sources: [{name: SENTINEL_PROJECT, type: cvat, project: SENTINEL_PROJECT}]}\n"
)


@pytest.mark.parametrize("blocked", [False, True])
def test_summary_and_errors_never_echo_values(
    isolated_config_path: Path,
    capture_logs: list[str],
    blocked: bool,  # noqa: FBT001 - pytest parameter
) -> None:
    isolated_config_path.write_text(_EVERY_SECTION, encoding="utf-8")
    if blocked:
        isolated_config_path.chmod(0o444)
    texts: list[str] = []
    try:
        CliApp().run(["setup", "--list"])
    except SystemExit as error:
        texts.append(str(error.code))
    texts.extend(capture_logs)
    assert any(str(isolated_config_path.resolve()) in text for text in texts)
    assert not any(sentinel in text for text in texts for sentinel in SENTINELS)


def test_an_old_file_with_odd_keys_is_migrated_before_the_command(tmp_path: Path, capture_logs: list[str]) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.11-int-key-duplicate-cvat"])
    CliApp().run(["setup", "--list"])
    assert read_config(path) == {
        "cvat": {"host": "https://sentinel-host.invalid", "username": "SENTINEL_LOGIN", "password": "SENTINEL_PASSWORD"}
    }
    assert [p.name for p in tmp_path.glob("config.yaml.pre-migration*.bak")] == ["config.yaml.pre-migration.bak"]
    assert any(str(path.resolve()) in m and "image_cache" in m for m in capture_logs)


@pytest.mark.parametrize("name", sorted(ODD_KEYS_ONLY))
def test_odd_keys_alone_leave_the_file_and_stop_with_the_strict_reader_error(
    isolated_config_path: Path, tmp_path: Path, capture_logs: list[str], name: str
) -> None:
    isolated_config_path.write_text(CURRENT_LAYOUTS[name].personal, encoding="utf-8")
    before = isolated_config_path.read_bytes()
    with pytest.raises(SystemExit) as caught:
        CliApp().run(["setup", "--list"])
    assert isinstance(caught.value.code, str)
    assert f"{isolated_config_path}, {ODD_KEYS_ONLY[name]}" in caught.value.code
    assert "unique strings" in caught.value.code
    assert isolated_config_path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [isolated_config_path.name]
    assert capture_logs == []  # no migration summary


@pytest.mark.parametrize("name", GLOBAL_AS_PERSONAL)
def test_a_global_file_passed_as_config_is_never_migrated(
    isolated_config_path: Path, tmp_path: Path, name: str
) -> None:
    isolated_config_path.write_text(CURRENT_LAYOUTS[name].personal, encoding="utf-8")
    isolated_config_path.chmod(0o664)
    before = isolated_config_path.read_bytes()
    with pytest.raises(SystemExit) as caught:
        CliApp().run(["setup", "--list"])
    assert isinstance(caught.value.code, str)
    assert str(isolated_config_path) in caught.value.code
    assert "--global-config" in caught.value.code
    assert "--migrate-config" not in caught.value.code
    assert isolated_config_path.read_bytes() == before
    assert stat.S_IMODE(isolated_config_path.stat().st_mode) == 0o664
    assert list(tmp_path.glob("config.yaml.pre-migration*.bak")) == []


@pytest.mark.parametrize(
    "content",
    [b"cvat: {username: a}\nsync_roots: {p: x}\nnote: 2024-13-45\n", b"note: " + b"[" * 5000 + b"]" * 5000 + b"\n"],
    ids=["invalid-date", "deep-nesting"],
)
def test_a_personal_file_yaml_cannot_load_leaves_merge_running(
    isolated_config_path: Path, tmp_path: Path, content: bytes
) -> None:
    isolated_config_path.write_bytes(content)
    old = write_dataset_csv(tmp_path / "old.csv", [csv_row("a.jpg")])
    new = write_dataset_csv(tmp_path / "new.csv", [csv_row("b.jpg")])
    CliApp().run(["merge", "--old", str(old), "--new", str(new), "-o", str(tmp_path / "merged.csv")])
    assert (tmp_path / "merged.csv").exists()
    assert isolated_config_path.read_bytes() == content
    assert list(tmp_path.glob("config.yaml.pre-migration*.bak")) == []


def test_a_reference_with_an_embedded_nul_leaves_merge_running(isolated_config_path: Path, tmp_path: Path) -> None:
    content = b'schema_version: 1\nglobal_config: "te\\0am.yaml"\ncvat: {username: a}\n'
    isolated_config_path.write_bytes(content)
    old = write_dataset_csv(tmp_path / "old.csv", [csv_row("a.jpg")])
    new = write_dataset_csv(tmp_path / "new.csv", [csv_row("b.jpg")])
    CliApp().run(["merge", "--old", str(old), "--new", str(new), "-o", str(tmp_path / "merged.csv")])
    assert (tmp_path / "merged.csv").exists()
    assert isolated_config_path.read_bytes() == content
    assert list(tmp_path.glob("config.yaml.pre-migration*.bak")) == []


def test_a_reference_that_is_a_symlink_loop_leaves_merge_running(isolated_config_path: Path, tmp_path: Path) -> None:
    loop = tmp_path / "loop.yaml"
    loop.symlink_to(loop)
    content = f"schema_version: 1\nglobal_config: {loop}\ncvat: {{username: a}}\ncache: {{images_root: /x}}\n".encode()
    isolated_config_path.write_bytes(content)
    old = write_dataset_csv(tmp_path / "old.csv", [csv_row("a.jpg")])
    new = write_dataset_csv(tmp_path / "new.csv", [csv_row("b.jpg")])
    CliApp().run(["merge", "--old", str(old), "--new", str(new), "-o", str(tmp_path / "merged.csv")])
    assert (tmp_path / "merged.csv").exists()
    assert isolated_config_path.read_bytes() == content
    assert list(tmp_path.glob("config.yaml.pre-migration*.bak")) == []


def _m3_files(directory: Path) -> Path:
    """Write an attached current personal file with a cache path, whose own global file lists a folder."""
    path = write_layout(directory, CURRENT_LAYOUTS["v0.17-attached"])
    team = directory / TEAM_FILE
    team.write_text(team.read_text(encoding="utf-8") + f"cache_folders: [{directory / 'f'}]\n", encoding="utf-8")
    return path


def test_m3_summary_names_no_path_values(tmp_path: Path, capture_logs: list[str]) -> None:
    path = _m3_files(tmp_path)
    CliApp().run(["setup", "--list"])
    summaries = [m for m in capture_logs if "удалены личные пути кэша" in m]
    assert len(summaries) == 1
    assert "cache_folders" in summaries[0]
    assert not any(sentinel in summaries[0] for sentinel in SENTINELS)
    assert "cache" not in read_config(path)


def test_m3_leaves_a_file_with_a_duplicated_section_to_the_strict_reader(
    isolated_config_path: Path, tmp_path: Path, capture_logs: list[str]
) -> None:
    path = _m3_files(tmp_path)
    assert path == isolated_config_path
    path.write_text(path.read_text(encoding="utf-8") + "cvat: {username: SENTINEL_LOGIN}\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(SystemExit) as caught:
        CliApp().run(["setup", "--list"])
    assert isinstance(caught.value.code, str)
    assert "unique strings" in caught.value.code
    assert path.read_bytes() == before
    assert list(tmp_path.glob("config.yaml.pre-migration*.bak")) == []
    assert not any("удалены личные пути кэша" in m for m in capture_logs)


def test_old_file_attached_to_a_folders_global_reports_cache_roots_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    path = write_layout(tmp_path, OLD_LAYOUTS["v0.2.0"])
    team = tmp_path / TEAM_FILE
    team.write_text(TEAM + f"cache_folders: [{tmp_path / 'f'}]\n", encoding="utf-8")
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(team))
    CliApp().run(["setup", "--list"])
    summaries = _summaries(capture_logs, path)
    assert len(summaries) == 1
    lines = summaries[0].splitlines()
    assert len([line for line in lines if "(cache_folders);" in line]) == 1
    assert len([line for line in lines if "файлы в прежних каталогах кэша не тронуты" in line]) == 1
    kept = [line for line in lines if line.startswith("Перенесены разделы:")]
    assert len(kept) == 1
    assert "cvat" in kept[0]
    assert "cache" not in kept[0]
    assert "cache" not in read_config(path)
    assert not any(sentinel in summaries[0] for sentinel in SENTINELS)


@_SKIP_ROOT
def test_m3_write_obstacle_only_warns_for_every_command(tmp_path: Path, capture_logs: list[str]) -> None:
    path = _m3_files(tmp_path)
    path.chmod(0o444)
    before = path.read_bytes()
    CliApp().run(["setup", "--list"])
    with pytest.raises(SystemExit):  # dataset prepare fails in its own handler: the dataset "ds" is unknown
        CliApp().run(
            [
                "dataset",
                "prepare",
                "ds",
                str(tmp_path / "t.csv"),
                "--source",
                str(tmp_path / "src"),
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
    assert len([m for m in capture_logs if "остаются в файле" in m]) == 2
    assert not any("cannot be migrated" in m for m in capture_logs)
    assert not any("(cache_folders):" in m for m in capture_logs)
    assert path.read_bytes() == before


def test_m3_does_nothing_when_an_environment_variable_selects_another_global_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _m3_files(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(_m3_files(other).with_name(TEAM_FILE)))
    before = path.read_bytes()
    CliApp().run(["setup", "--list"])
    assert path.read_bytes() == before


def test_leftover_personal_paths_warn_once_per_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    personal = write_split_config_yaml(
        tmp_path / "config.yaml",
        project_ids={"proj": 5},
        global_sections={"cache_folders": [str(tmp_path / "f")]},
        cache={"images_root": "/sentinel-root/images"},
    )
    detach_to_environment(personal, monkeypatch)
    CliApp().run(["setup", "--list"])
    leftovers = [m for m in capture_logs if "(cache_folders):" in m]
    assert len(leftovers) == 1
    assert "cache.images_root" in leftovers[0]
    assert "/sentinel-root" not in leftovers[0]


def test_doctor_gets_no_leftover_warning_from_the_pre_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    personal = write_split_config_yaml(
        tmp_path / "config.yaml",
        project_ids={"proj": 5},
        global_sections={"cache_folders": [str(tmp_path / "f")]},
        cache={"images_root": "/sentinel-root/images"},
    )
    detach_to_environment(personal, monkeypatch)
    monkeypatch.setattr("cveta2.interfaces.cli.run_doctor", lambda _args: None)
    CliApp().run(["doctor"])
    assert not any("(cache_folders):" in m for m in capture_logs)
