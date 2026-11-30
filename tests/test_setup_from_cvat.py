"""`cveta2 setup --global --from-cvat`: the global configuration from the projects of a CVAT organization."""

import argparse
from collections.abc import Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, cast

import pytest

from cveta2.adapters.config.project import _shared_policy_lock, read_config
from cveta2.adapters.config.projects_cache import load_projects_cache
from cveta2.adapters.config.settings import CvatConfig, get_projects_cache_path
from cveta2.adapters.files.cache_folders import CacheFolderRootError
from cveta2.domain.configuration.models import ConfigurationError
from cveta2.domain.errors import CvatApiError, Cveta2Error
from cveta2.domain.models import ProjectInfo
from cveta2.interfaces.cli import CliApp
from cveta2.interfaces.commands.setup import run_setup, validate_setup_request
from tests.helpers import (
    listing_api,
    mock_client_ctx,
    output_tree,
    parse_cli_args,
    patch_cli_client,
    recording_factory,
    write_config_yaml,
)
from tests.legacy_layouts import OLD_LAYOUTS, write_layout, write_team

_HOST = "https://cvat.example.com"
_ORG = "my-team"
_OTHER = "https://old.example.com"
_LISTING = (
    ProjectInfo(id=3, name="retail"),
    ProjectInfo(id=7, name="Retail shelves"),
    ProjectInfo(id=9, name="2024"),
)
_CREDENTIALS = {"username": "alice", "password": "private"}


@pytest.fixture(autouse=True)
def _no_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")


def standalone(tmp_path: Path, **cvat: object) -> Path:
    """Write a personal file with credentials and, when given, its own CVAT address."""
    return write_config_yaml(tmp_path / "config.yaml", cvat={**_CREDENTIALS, **cvat})


def team(
    path: Path,
    *,
    host: str = _HOST,
    organization: str | None = _ORG,
    projects: Mapping[str, object] | None = None,
    **top: object,
) -> Path:
    """Write a global file."""
    return write_config_yaml(
        path, schema_version=1, cvat={"host": host, "organization": organization}, projects=dict(projects or {}), **top
    )


def folders(tmp_path: Path) -> tuple[Path, Path]:
    """Create two disks and return the shared cache folder of each, not created."""
    (tmp_path / "disk01").mkdir()
    (tmp_path / "disk02").mkdir()
    return tmp_path / "disk01" / "cveta2-cache", tmp_path / "disk02" / "cveta2-cache"


def run(cfg: Path, *argv: str) -> None:
    run_setup(parse_cli_args("setup", "--config", str(cfg), *argv))


def from_cvat(cfg: Path, target: Path, *argv: str) -> None:
    run(cfg, "--global", "--global-config", str(target), "--from-cvat", *argv)


def connected(api: Any = None) -> tuple[list[CvatConfig], AbstractContextManager[object]]:
    """Return the configurations the fake CVAT is entered with and the patch that installs it."""
    seen: list[CvatConfig] = []
    return seen, patch_cli_client(factory=recording_factory(api or listing_api(*_LISTING), seen))


def refused(tmp_path: Path, cfg: Path, *argv: str) -> str:
    """Return the refusal of a run that must neither log in nor write anything."""
    before = output_tree(tmp_path)
    seen, patch = connected()
    with patch, pytest.raises(Cveta2Error) as caught:
        run(cfg, *argv)
    assert seen == []
    assert output_tree(tmp_path) == before
    return str(caught.value)


def project_ids(path: Path) -> dict[str, int]:
    """Return the CVAT ID of every project definition of a global file, by key."""
    projects = cast("dict[str, dict[str, int]]", read_config(path)["projects"])
    return {key: definition["id"] for key, definition in projects.items()}


def cvat_section(path: Path) -> dict[str, object]:
    return cast("dict[str, object]", read_config(path)["cvat"])


def test_from_cvat_creates_the_global_file_with_every_project(tmp_path: Path) -> None:
    cfg = standalone(tmp_path, host=_HOST, organization=_ORG)
    d1, d2 = folders(tmp_path)
    target = tmp_path / "team" / "global-config.yaml"
    (tmp_path / "team").mkdir()
    seen, patch = connected()
    with patch:
        from_cvat(cfg, target, "--cache-folder", str(d1), "--cache-folder", str(d2))  # no --host
    written = read_config(target)
    assert written["cvat"] == {"host": _HOST, "organization": _ORG}
    assert written["local_overrides"] is True
    assert project_ids(target) == {"retail": 3, "project-7": 7, "project-9": 9}
    assert written["cache_folders"] == [str(d1), str(d2)]
    assert d1.is_dir()
    assert d2.is_dir()
    saved = read_config(cfg)
    assert saved["schema_version"] == 1
    assert saved["global_config"] == str(target.resolve())
    assert saved["cvat"] == _CREDENTIALS
    assert seen[0].host == _HOST


def test_from_cvat_without_cache_folder_writes_no_key(tmp_path: Path) -> None:
    target = tmp_path / "team.yaml"
    _, patch = connected()
    with patch:
        from_cvat(standalone(tmp_path), target, "--host", _HOST)
    assert "cache_folders" not in read_config(target)


def test_from_cvat_writes_nothing_when_login_fails(tmp_path: Path) -> None:
    cfg = standalone(tmp_path)
    d1, _ = folders(tmp_path)
    before = output_tree(tmp_path)

    def failing(_cfg: CvatConfig) -> object:
        raise CvatApiError("fake login failure", status_code=401)

    with patch_cli_client(factory=failing), pytest.raises(CvatApiError):
        from_cvat(cfg, tmp_path / "team.yaml", "--host", _HOST, "--cache-folder", str(d1))
    assert output_tree(tmp_path) == before


def test_from_cvat_writes_nothing_when_listing_fails(tmp_path: Path) -> None:
    cfg = standalone(tmp_path)
    d1, _ = folders(tmp_path)
    before = output_tree(tmp_path)
    _, patch = connected(listing_api(*_LISTING, list_failures=1))
    with patch, pytest.raises(CvatApiError):
        from_cvat(cfg, tmp_path / "team.yaml", "--host", _HOST, "--cache-folder", str(d1))
    assert output_tree(tmp_path) == before


_ELSEWHERE = ProjectInfo(id=21, name="elsewhere")  # a project of another organization the user belongs to


def reaching_api() -> Any:
    """Return a fake CVAT that lists the listing projects in every context plus one project of another organization.

    Like CVAT, it lists that project when no organization is selected and
    with its own slug, never for the personal workspace or for ``_ORG``.
    """
    api = listing_api(*_LISTING)
    api.organization_projects = {"elsewhere-team": [_ELSEWHERE]}
    return api


def test_from_cvat_sets_the_organization_before_listing(tmp_path: Path) -> None:
    api = listing_api(*_LISTING)
    _, patch = connected(api)
    with patch:
        from_cvat(standalone(tmp_path), tmp_path / "a.yaml", "--host", _HOST, "--organization", _ORG)
    assert api.organization_calls == [_ORG]
    client = mock_client_ctx()
    client.list_projects.return_value = [ProjectInfo(id=3, name="retail")]
    with patch_cli_client(client):
        from_cvat(standalone(tmp_path), tmp_path / "b.yaml", "--host", _HOST)
    names = [entry[0] for entry in client.mock_calls if entry[0] in {"set_organization", "list_projects"}]
    assert names == ["list_projects"]
    assert cvat_section(tmp_path / "b.yaml")["organization"] is None


def test_from_cvat_without_organization_defines_every_reachable_project(tmp_path: Path) -> None:
    """No organization selects none: the listing is the one commands through the new file get."""
    cfg = standalone(tmp_path, organization="personal-org")  # a personal organization is not this run's address
    target = tmp_path / "team.yaml"
    api = reaching_api()
    seen, patch = connected(api)
    with patch:
        from_cvat(cfg, target, "--host", _HOST)
    assert project_ids(target) == {"retail": 3, "project-7": 7, "project-9": 9, "elsewhere": 21}
    assert [entry.organization for entry in seen] == [None]
    assert api.organization_calls == []
    assert cvat_section(target)["organization"] is None
    assert load_projects_cache(get_projects_cache_path(cfg), org="") == []


def test_from_cvat_with_organization_defines_only_its_projects(tmp_path: Path) -> None:
    target = tmp_path / "team.yaml"
    api = reaching_api()
    _, patch = connected(api)
    with patch:
        from_cvat(standalone(tmp_path), target, "--host", _HOST, "--organization", _ORG)
    assert api.organization_calls == [_ORG]
    assert project_ids(target) == {"retail": 3, "project-7": 7, "project-9": 9}


def test_from_cvat_refreshes_projects_yaml(tmp_path: Path) -> None:
    cfg = standalone(tmp_path)
    _, patch = connected()
    with patch:
        from_cvat(cfg, tmp_path / "team.yaml", "--host", _HOST, "--organization", _ORG)
    assert load_projects_cache(get_projects_cache_path(cfg), org=_ORG) == list(_LISTING)


def test_from_cvat_summary_holds_counts_only(tmp_path: Path, capture_info_logs: list[str]) -> None:
    d1, d2 = folders(tmp_path)
    _, patch = connected()
    with patch:
        from_cvat(
            standalone(tmp_path),
            tmp_path / "team.yaml",
            *("--host", _HOST, "--organization", _ORG),
            *("--cache-folder", str(d1), "--cache-folder", str(d2)),
        )
    lines = [line.replace(str(tmp_path), "") for line in capture_info_logs]  # a pytest-2024 base cannot match
    assert any("добавлено описаний проектов: 3, уже были описаны: 0" in line for line in lines)
    assert any("(cache_folders) записаны: 2" in line for line in lines)
    for value in (_HOST, _ORG, "alice", "private", "Retail shelves", "2024"):
        assert not any(value in line for line in lines)


@pytest.mark.parametrize("host", [_HOST, _HOST + "/"])
def test_from_cvat_drops_a_matching_personal_address_silently(
    tmp_path: Path, host: str, capture_logs: list[str]
) -> None:
    cfg = standalone(tmp_path, host=host, organization=_ORG)
    _, patch = connected()
    with patch:
        from_cvat(cfg, tmp_path / "team.yaml", "--host", _HOST, "--organization", _ORG)
    assert read_config(cfg)["cvat"] == _CREDENTIALS
    assert not any("cvat.host" in message for message in capture_logs)


@pytest.mark.parametrize("personal", [{"host": _OTHER}, {"organization": "x"}, {"host": "ftp://x"}])
def test_from_cvat_drops_a_differing_personal_address_with_a_warning(
    tmp_path: Path, personal: dict[str, str], capture_logs: list[str]
) -> None:
    cfg = standalone(tmp_path, **personal)
    _, patch = connected()
    with patch:
        from_cvat(cfg, tmp_path / "team.yaml", "--host", _HOST, "--organization", _ORG)
    assert read_config(cfg)["cvat"] == _CREDENTIALS
    warned = [message for message in capture_logs if "cvat.host" in message]
    assert len(warned) == 1
    assert str(cfg) in warned[0]
    assert "old.example.com" not in warned[0]


def test_from_cvat_removes_the_new_global_file_when_attach_fails(tmp_path: Path) -> None:
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat=_CREDENTIALS, extra=1)
    before = cfg.read_bytes()
    target = tmp_path / "team.yaml"
    _, patch = connected()
    with patch, pytest.raises(ConfigurationError, match="cannot be attached"):
        from_cvat(cfg, target, "--host", _HOST)
    assert not target.exists()
    assert cfg.read_bytes() == before
    assert not (tmp_path / "projects.yaml").exists()


@pytest.mark.parametrize("target_state", ["new", "existing"])
def test_from_cvat_does_not_warn_about_the_address_when_attach_fails(
    tmp_path: Path, target_state: str, capture_logs: list[str]
) -> None:
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat={**_CREDENTIALS, "host": _OTHER}, extra=1)
    before = cfg.read_bytes()
    target = tmp_path / "team.yaml"
    if target_state == "existing":
        team(target)
    _, patch = connected()
    with patch, pytest.raises(ConfigurationError, match="cannot be attached"):
        from_cvat(cfg, target, "--host", _HOST)
    assert cfg.read_bytes() == before  # the personal address is still there
    assert not any("отличался" in message for message in capture_logs)


@pytest.mark.parametrize("obstacle", ["missing-parent", "file"])
def test_from_cvat_root_that_cannot_be_created_is_refused_before_login(tmp_path: Path, obstacle: str) -> None:
    d1, d2 = folders(tmp_path)
    if obstacle == "file":
        d2.write_bytes(b"")
    blocked = d2 if obstacle == "file" else tmp_path / "absent" / "c"
    cfg = standalone(tmp_path)
    before = output_tree(tmp_path)
    seen, patch = connected()
    with patch, pytest.raises(CacheFolderRootError):
        from_cvat(
            cfg, tmp_path / "team.yaml", "--host", _HOST, "--cache-folder", str(d1), "--cache-folder", str(blocked)
        )
    assert seen == []
    assert output_tree(tmp_path) == before  # the first folder is not created either


def test_from_cvat_stops_when_a_root_cannot_be_created(tmp_path: Path) -> None:
    d1, d2 = folders(tmp_path)
    target = tmp_path / "team.yaml"
    cfg = standalone(tmp_path)
    personal = cfg.read_bytes()
    client = mock_client_ctx()

    def listing() -> list[ProjectInfo]:
        d2.write_bytes(b"")  # appears after the check that runs before login
        return list(_LISTING)

    client.list_projects.side_effect = listing
    with patch_cli_client(client), pytest.raises(CacheFolderRootError):
        from_cvat(cfg, target, "--host", _HOST, "--cache-folder", str(d1), "--cache-folder", str(d2))
    assert client.list_projects.call_count == 1  # after the listing
    assert not target.exists()
    assert cfg.read_bytes() == personal
    assert not (tmp_path / "projects.yaml").exists()
    assert d1.is_dir()  # a root created earlier in the run stays, empty
    assert list(d1.iterdir()) == []


def test_from_cvat_invalid_cache_folder_is_refused_before_login(tmp_path: Path) -> None:
    d1, _ = folders(tmp_path)
    cfg = standalone(tmp_path, host=_HOST, organization=_ORG)  # the address resolves; the list check fires
    message = refused(
        tmp_path,
        cfg,
        *("--global", "--global-config", str(tmp_path / "team.yaml"), "--from-cvat"),
        *("--cache-folder", str(d1), "--cache-folder", str(d1 / "sub")),
    )
    assert "--cache-folder" in message
    assert str(tmp_path) not in message


def test_from_cvat_with_zero_projects_creates_a_file_without_definitions(
    tmp_path: Path, capture_info_logs: list[str]
) -> None:
    client = mock_client_ctx()
    client.list_projects.return_value = []
    with patch_cli_client(client):
        from_cvat(standalone(tmp_path), tmp_path / "team.yaml", "--host", _HOST)
    assert read_config(tmp_path / "team.yaml")["projects"] == {}
    assert any("добавлено описаний проектов: 0, уже были описаны: 0" in line for line in capture_info_logs)


def test_from_cvat_creates_the_target_named_by_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "env-team.yaml"
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(target))
    cfg = standalone(tmp_path)
    _, patch = connected()
    with patch:
        run(cfg, "--global", "--from-cvat", "--host", _HOST)
    assert target.is_file()
    assert read_config(cfg)["global_config"] == str(target.resolve())


def test_from_cvat_environment_host_with_a_trailing_slash_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVAT_HOST", _HOST + "/")
    monkeypatch.setenv("CVAT_ORGANIZATION", _ORG)
    seen, patch = connected()
    with patch:
        from_cvat(standalone(tmp_path), tmp_path / "team.yaml", "--host", _HOST, "--organization", _ORG)
    assert seen[0].host == _HOST


def _attached_elsewhere(tmp_path: Path) -> Path:
    other = team(tmp_path / "other.yaml", host=_OTHER)
    return write_config_yaml(tmp_path / "config.yaml", schema_version=1, global_config=str(other), cvat=_CREDENTIALS)


def test_from_cvat_never_uses_the_attached_global_files_address(tmp_path: Path) -> None:
    cfg = _attached_elsewhere(tmp_path)
    message = refused(tmp_path, cfg, "--global", "--global-config", str(tmp_path / "team.yaml"), "--from-cvat")
    assert "--host URL" in message


def test_from_cvat_attaches_a_personal_file_attached_to_another_server(tmp_path: Path) -> None:
    cfg = _attached_elsewhere(tmp_path)
    target = tmp_path / "team.yaml"
    seen, patch = connected()
    with patch:
        from_cvat(cfg, target, "--host", _HOST, "--organization", _ORG)
    assert seen[0].host == _HOST
    assert read_config(cfg)["global_config"] == str(target.resolve())


def _t(tmp_path: Path) -> tuple[str, ...]:
    return ("--global", "--global-config", str(tmp_path / "team.yaml"), "--from-cvat")


def test_from_cvat_without_global_is_refused(tmp_path: Path) -> None:
    cfg = standalone(tmp_path, host=_HOST)
    message = refused(tmp_path, cfg, "--global-config", str(tmp_path / "team.yaml"), "--from-cvat")
    assert "--from-cvat работает только с --global" in message


def test_from_cvat_without_a_target_is_refused(tmp_path: Path) -> None:
    message = refused(tmp_path, standalone(tmp_path, host=_HOST), "--global", "--from-cvat")
    assert "--global-config PATH" in message
    assert "CVETA2_GLOBAL_CONFIG" in message


def test_from_cvat_with_an_empty_global_config_is_refused_as_without_a_target(tmp_path: Path) -> None:
    cfg = standalone(tmp_path, host=_HOST)
    message = refused(tmp_path, cfg, "--global", "--global-config", "", "--from-cvat")  # an unset shell variable
    assert "--global-config PATH" in message
    assert "CVETA2_GLOBAL_CONFIG" in message


def test_from_cvat_without_any_address_is_refused_before_login(tmp_path: Path) -> None:
    message = refused(tmp_path, standalone(tmp_path), *_t(tmp_path))
    assert "--host URL" in message
    assert "localhost" not in message


def test_from_cvat_organization_without_host_on_a_new_target_is_refused_before_login(tmp_path: Path) -> None:
    message = refused(tmp_path, standalone(tmp_path, host=_HOST), *_t(tmp_path), "--organization", _ORG)
    assert "--host URL --organization SLUG" in message


def test_from_cvat_environment_that_differs_on_a_new_target_is_refused_before_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CVAT_HOST", _OTHER)
    assert "CVAT_HOST" in refused(tmp_path, standalone(tmp_path), *_t(tmp_path), "--host", _HOST)


def test_from_cvat_environment_that_differs_from_the_existing_target_is_refused_before_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team(tmp_path / "team.yaml")
    monkeypatch.setenv("CVAT_HOST", _OTHER)
    assert "CVAT_HOST" in refused(tmp_path, standalone(tmp_path), *_t(tmp_path))


def test_from_cvat_flag_that_differs_from_the_existing_target_is_refused_before_login(tmp_path: Path) -> None:
    target = team(tmp_path / "team.yaml")
    message = refused(tmp_path, standalone(tmp_path), *_t(tmp_path), "--host", _OTHER)
    assert "--host" in message
    assert str(target.resolve()) in message


def test_from_cvat_invalid_existing_target_stops_before_login(tmp_path: Path) -> None:
    target = write_config_yaml(tmp_path / "team.yaml", schema_version=1, cvat={"host": "ftp://x"})
    message = refused(tmp_path, standalone(tmp_path), *_t(tmp_path))  # a ConfigurationError, caught as Cveta2Error
    assert str(target.resolve()) in message
    assert "cvat.host" in message


def test_from_cvat_invalid_existing_target_is_refused_without_its_clearml_names(tmp_path: Path) -> None:
    publication = {
        "clearml": {"project": "SENTINEL-PROJECT", "dataset": "SENTINEL-DATASET"},
        "api_url": "https://classes.example.com/api",
    }
    target = team(
        tmp_path / "team.yaml",
        projects={"one": {"id": 1, "publication": publication}, "two": {"id": 2, "publication": publication}},
    )
    message = refused(tmp_path, standalone(tmp_path), *_t(tmp_path))
    assert str(target.resolve()) in message
    assert "ClearML destination pairs must be unique" in message
    assert "SENTINEL" not in message


def test_from_cvat_cli_migrates_an_old_personal_file_first(tmp_path: Path) -> None:
    cfg = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])  # standalone, with its own CVAT address
    target = tmp_path / "team.yaml"
    _, patch = connected(listing_api(ProjectInfo(id=12, name="main")))
    with patch:
        CliApp().run(["setup", "--config", str(cfg), "--global", "--global-config", str(target), "--from-cvat"])
    assert read_config(target)["cvat"] == {"host": "https://sentinel-host.invalid", "organization": "SENTINEL_ORG"}
    assert read_config(cfg)["global_config"] == str(target.resolve())
    assert "host" not in cvat_section(cfg)
    assert (tmp_path / "config.yaml.pre-migration.bak").is_file()


def _existing(tmp_path: Path, **projects: dict[str, object]) -> Path:
    return team(tmp_path / "team.yaml", projects=projects or {"retail": {"id": 3, "sync_root": "s3://b/r"}})


def test_from_cvat_on_an_existing_file_adds_only_missing_ids(tmp_path: Path, capture_info_logs: list[str]) -> None:
    target = _existing(tmp_path)
    _, patch = connected(listing_api(ProjectInfo(id=3, name="renamed"), ProjectInfo(id=8, name="retail")))
    with patch:
        from_cvat(standalone(tmp_path), target)
    written = read_config(target)
    assert project_ids(target) == {"retail": 3, "project-8": 8}
    assert cast("dict[str, dict[str, object]]", written["projects"])["retail"]["sync_root"] == "s3://b/r"
    assert "local_overrides" not in written
    assert any("добавлено описаний проектов: 1, уже были описаны: 1" in line for line in capture_info_logs)
    assert not any("Создана и подключена" in line for line in capture_info_logs)


def test_from_cvat_on_an_existing_file_without_changes_does_not_write(
    tmp_path: Path, capture_info_logs: list[str]
) -> None:
    target = _existing(tmp_path)
    before = target.read_bytes()
    inode = target.stat().st_ino
    cfg = standalone(tmp_path)
    _, patch = connected(listing_api(ProjectInfo(id=3, name="retail")))
    with patch:
        from_cvat(cfg, target)
    assert target.read_bytes() == before
    assert target.stat().st_ino == inode
    assert any(line.endswith("не изменена.") for line in capture_info_logs)
    assert read_config(cfg)["global_config"] == str(target.resolve())


def test_from_cvat_never_renames_or_removes_definitions(tmp_path: Path) -> None:
    target = _existing(tmp_path, retail={"id": 3}, old={"id": 4})
    before = target.read_bytes()
    _, patch = connected(listing_api(ProjectInfo(id=3, name="renamed")))  # 4 deleted or not visible
    with patch:
        from_cvat(standalone(tmp_path), target)
    assert target.read_bytes() == before


def test_from_cvat_replaces_cache_folders_only_when_given(tmp_path: Path, capture_info_logs: list[str]) -> None:
    d1, d2 = folders(tmp_path)
    d1.mkdir()
    target = team(tmp_path / "team.yaml", projects={"retail": {"id": 3}}, cache_folders=[str(d1)])
    cfg = standalone(tmp_path)
    _, patch = connected(listing_api(ProjectInfo(id=3, name="retail")))
    with patch:
        from_cvat(cfg, target)
        assert read_config(target)["cache_folders"] == [str(d1)]
        assert not any("(cache_folders) записаны" in line for line in capture_info_logs)
        from_cvat(cfg, target, "--cache-folder", str(d2))
    assert read_config(target)["cache_folders"] == [str(d2)]
    assert d2.is_dir()
    assert any("(cache_folders) записаны: 1" in line for line in capture_info_logs)


def test_from_cvat_creates_the_roots_of_an_unchanged_folder_list_without_writing(
    tmp_path: Path, capture_info_logs: list[str]
) -> None:
    d1, _ = folders(tmp_path)  # listed in the file, not created yet
    target = team(tmp_path / "team.yaml", projects={"retail": {"id": 3}}, cache_folders=[str(d1)])
    before = target.read_bytes()
    inode = target.stat().st_ino
    _, patch = connected(listing_api(ProjectInfo(id=3, name="retail")))
    with patch:
        from_cvat(standalone(tmp_path), target, "--cache-folder", str(d1))
    assert d1.is_dir()
    assert target.read_bytes() == before
    assert target.stat().st_ino == inode
    assert not any("(cache_folders) записаны" in line for line in capture_info_logs)


def test_from_cvat_uses_the_existing_targets_address(tmp_path: Path, capture_logs: list[str]) -> None:
    target = _existing(tmp_path)
    cfg = standalone(tmp_path, host=_OTHER)
    seen, patch = connected()
    with patch:
        from_cvat(cfg, target)
    assert seen[0].host == _HOST
    assert "host" not in cvat_section(cfg)
    assert len([message for message in capture_logs if "cvat.host" in message]) == 1


def test_from_cvat_reattaches_a_personal_file_attached_elsewhere(tmp_path: Path) -> None:
    target = _existing(tmp_path)
    cfg = write_config_yaml(
        tmp_path / "config.yaml", schema_version=1, global_config=str(tmp_path / "gone.yaml"), cvat=_CREDENTIALS
    )
    _, patch = connected()
    with patch:
        from_cvat(cfg, target)
    assert read_config(cfg)["global_config"] == str(target.resolve())


_STRAY_OVERRIDES = "Локальные переопределения в личной конфигурации"


def _attached_elsewhere_with_overrides(tmp_path: Path, *keys: str) -> Path:
    """Write a personal file attached to another global file, with a local override of each of its *keys*."""
    other = team(tmp_path / "other.yaml", projects={key: {"id": 900 + n} for n, key in enumerate(keys)})
    overrides = {key: {"publication": {"clearml": {"dataset": "mine"}}} for key in keys}
    return write_config_yaml(
        tmp_path / "config.yaml",
        schema_version=1,
        global_config=str(other),
        cvat=_CREDENTIALS,
        overrides={"projects": overrides},
    )


@pytest.mark.parametrize("target_exists", [True, False])
def test_from_cvat_warns_about_overrides_of_projects_the_target_lacks(
    tmp_path: Path, capture_logs: list[str], *, target_exists: bool
) -> None:
    cfg = _attached_elsewhere_with_overrides(tmp_path, "ghost-one", "ghost-two", "retail")
    target = team(tmp_path / "team.yaml", local_overrides=True) if target_exists else tmp_path / "team.yaml"
    _, patch = connected()
    with patch:
        from_cvat(cfg, target, "--host", _HOST, "--organization", _ORG)
    assert read_config(cfg)["global_config"] == str(target.resolve())
    # The listing holds a project named "retail", so the target defines that key; the two others it lacks.
    assert "retail" in project_ids(target)
    warnings = [message for message in capture_logs if _STRAY_OVERRIDES in message]
    assert len(warnings) == 1
    assert "(2)" in warnings[0]
    assert "cveta2 setup --project P --unset publication" in warnings[0]
    assert str(cfg) in warnings[0]
    assert "ghost" not in warnings[0]


def test_from_cvat_does_not_warn_about_overrides_of_projects_the_target_defines(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    cfg = _attached_elsewhere_with_overrides(tmp_path, "retail")
    _, patch = connected()
    with patch:
        from_cvat(cfg, tmp_path / "team.yaml", "--host", _HOST, "--organization", _ORG)
    assert [message for message in capture_logs if _STRAY_OVERRIDES in message] == []


def test_from_cvat_overrides_warning_names_a_command_that_removes_them(tmp_path: Path, capture_logs: list[str]) -> None:
    cfg = _attached_elsewhere_with_overrides(tmp_path, "ghost")
    target = tmp_path / "team.yaml"
    _, patch = connected()
    with patch:
        from_cvat(cfg, target, "--host", _HOST, "--organization", _ORG)
    assert len([message for message in capture_logs if _STRAY_OVERRIDES in message]) == 1
    with pytest.raises(ConfigurationError, match="которых нет в общей конфигурации"):
        run(cfg, "--list")
    run(cfg, "--project", "ghost", "--unset", "publication")
    assert "overrides" not in read_config(cfg)
    run(cfg, "--list")


def test_from_cvat_attach_failure_keeps_an_existing_file(tmp_path: Path) -> None:
    target = _existing(tmp_path)
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat=_CREDENTIALS, extra=1)
    _, patch = connected()
    with patch, pytest.raises(ConfigurationError, match="cannot be attached"):
        from_cvat(cfg, target)
    assert target.is_file()
    assert "project-7" in project_ids(target)


def test_from_cvat_stops_while_another_writer_holds_the_lock(tmp_path: Path) -> None:
    target = _existing(tmp_path)
    cfg = standalone(tmp_path)
    before, personal_before = target.read_bytes(), cfg.read_bytes()
    _, patch = connected()
    with (
        patch,
        _shared_policy_lock(target.resolve()),
        pytest.raises(ConfigurationError, match="another writer may be active"),
    ):
        from_cvat(cfg, target)
    assert target.read_bytes() == before
    assert cfg.read_bytes() == personal_before


def _race(monkeypatch: pytest.MonkeyPatch, host: str = _HOST) -> list[bytes]:
    """Make the exclusive creation find the file another writer just created."""
    written: list[bytes] = []

    def racer(_source: object, destination: object) -> None:
        path = team(Path(str(destination)), host=host, projects={"retail": {"id": 3}})
        written.append(path.read_bytes())
        raise FileExistsError(destination)

    monkeypatch.setattr("cveta2.adapters.config.project.os.link", racer)
    return written


def test_from_cvat_creation_that_loses_the_race_continues_on_the_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    _race(monkeypatch)
    cfg = standalone(tmp_path)
    target = tmp_path / "team.yaml"
    _, patch = connected()
    with patch:
        from_cvat(cfg, target, "--host", _HOST, "--organization", _ORG)
    assert project_ids(target) == {"retail": 3, "project-7": 7, "project-9": 9}
    assert read_config(cfg)["global_config"] == str(target.resolve())
    assert not any("Создана и подключена" in line for line in capture_info_logs)


def test_from_cvat_lost_race_never_removes_the_other_writers_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _race(monkeypatch)
    cfg = write_config_yaml(tmp_path / "config.yaml", cvat=_CREDENTIALS, extra=1)
    target = tmp_path / "team.yaml"
    _, patch = connected()
    with patch, pytest.raises(ConfigurationError, match="cannot be attached"):
        from_cvat(cfg, target, "--host", _HOST, "--organization", _ORG)
    assert target.is_file()
    assert set(project_ids(target)) == {"retail", "project-7", "project-9"}


def test_from_cvat_lost_race_to_another_server_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    racer_bytes = _race(monkeypatch, host=_OTHER)
    target = tmp_path / "team.yaml"
    cfg = standalone(tmp_path)
    personal = cfg.read_bytes()
    _, patch = connected()
    with patch, pytest.raises(ConfigurationError, match="differs from the address this command listed"):
        from_cvat(cfg, target, "--host", _HOST, "--organization", _ORG)
    assert [target.read_bytes()] == racer_bytes
    assert cfg.read_bytes() == personal


def test_from_cvat_cli_attaches_a_migrated_file_to_the_existing_target(tmp_path: Path, capture_logs: list[str]) -> None:
    cfg = write_layout(tmp_path, OLD_LAYOUTS["v0.1.0"])
    target = write_team(tmp_path)  # host https://team-cvat.example, organization team, `main` id 12
    _, patch = connected(listing_api(ProjectInfo(id=12, name="main"), ProjectInfo(id=13, name="new")))
    with patch:
        CliApp().run(["setup", "--config", str(cfg), "--global", "--global-config", str(target), "--from-cvat"])
    assert project_ids(target) == {"main": 12, "new": 13}
    assert read_config(cfg)["global_config"] == str(target.resolve())
    assert not any("отличался" in message for message in capture_logs)


@pytest.mark.parametrize(
    ("extra", "fragments"),
    [
        (["--list"], ["--list", "cveta2 setup --list"]),
        (["--migrate-config"], ["cveta2 setup --migrate-config"]),
        (["--reset"], ["cveta2 setup --reset"]),
        (["--unset", "local-overrides"], ["--unset", "cveta2 setup --global --unset OPTION"]),
        (["--unset", "sync-root"], ["--unset", "cveta2 setup --global --project P --unset OPTION"]),
        (["--unset", "images-root", "sync-root"], ["cveta2 setup --global --project P --unset OPTION"]),
        (["--unset", "images-dir"], ["cveta2 setup --project P --unset OPTION"]),
        (["-p", "retail"], ["--project", "cveta2 setup --global --project P"]),
        (["-p", "retail", "--images-dir", "/d"], ["--project не сочетается"]),
        (["--username", "bob"], ["cveta2 setup --username …"]),
        (["--password"], ["cveta2 setup --password"]),
        (["--images-root", "/d"], ["cveta2 setup --images-root …"]),
        (["--local-overrides", "off"], ["cveta2 setup --global --local-overrides on|off"]),
        (["--sync-root", "s3://b/x"], ["cveta2 setup --global --project P --sync-root …"]),
        (["--dataset-name", "x"], ["cveta2 setup --global --project P --dataset-name …"]),
        (["--empty-class", "3"], ["--empty-class", "cveta2 setup --global --project P --empty-class …"]),
    ],
)
def test_from_cvat_refuses_every_other_option(tmp_path: Path, extra: list[str], fragments: list[str]) -> None:
    cfg = standalone(tmp_path)
    target = tmp_path / "team.yaml"
    message = refused(tmp_path, cfg, "--global", "--global-config", str(target), "--from-cvat", "--host", _HOST, *extra)
    assert "не сочетается с --from-cvat" in message
    for fragment in fragments:
        assert fragment in message


def separate_command(message: str, values: Mapping[str, str]) -> argparse.Namespace:
    """Parse the separate command a refusal names, with its placeholders filled in from *values*."""
    words = message.rsplit(": ", 1)[1].split()
    assert words[0] == "cveta2"
    return parse_cli_args(*(values.get(word, word) for word in words[1:]))


def test_from_cvat_unset_refusal_names_a_command_that_setup_accepts(tmp_path: Path) -> None:
    message = refused(
        tmp_path, standalone(tmp_path), *_t(tmp_path), "--host", _HOST, "--unset", "images-root", "username"
    )
    args = separate_command(message, {"OPTION": "images-root"})
    validate_setup_request(args, attached=True)  # raises when setup refuses the command
    assert args.unset == ["images-root"]
    assert args.global_scope is False


@pytest.mark.parametrize(("operand", "global_scope"), [("images-dir", False), ("sync-root", True)])
def test_from_cvat_unset_refusal_names_the_project_for_a_per_project_option(
    tmp_path: Path, *, operand: str, global_scope: bool
) -> None:
    message = refused(tmp_path, standalone(tmp_path), *_t(tmp_path), "--host", _HOST, "--unset", operand)
    args = separate_command(message, {"P": "retail", "OPTION": operand})
    validate_setup_request(args, attached=True)  # raises when setup refuses the command
    assert args.project == "retail"
    assert args.unset == [operand]
    assert args.global_scope is global_scope


def test_from_cvat_project_refusal_names_a_command_that_setup_accepts(tmp_path: Path) -> None:
    message = refused(
        tmp_path, standalone(tmp_path), *_t(tmp_path), "--host", _HOST, "-p", "retail", "--images-dir", "/d"
    )
    args = separate_command(message, {"P": "retail", "…": "/d"})
    validate_setup_request(args, attached=True)  # raises when setup refuses the command
    assert args.project == "retail"
    assert args.images_dir == Path("/d")
    assert args.global_scope is False


_NOT_APPLIED = "не применяется: общая конфигурация задаёт общие каталоги кэша (cache_folders)"
_PERSONAL_CACHE = [
    pytest.param(["--images-root", "/d"], "--images-root", id="images-root"),
    pytest.param(["--tasks-root", "/d"], "--tasks-root", id="tasks-root"),
    pytest.param(["-p", "retail", "--images-dir", "/d"], "--images-dir", id="images-dir"),
]


def _accepted_by_setup(message: str, folder: Path) -> None:
    """Check that the command a personal-cache refusal names is one ``setup`` accepts with folders listed."""
    args = separate_command(message, {"DIR": str(folder)})
    validate_setup_request(args, attached=True, cache_folders=[folder])  # raises when setup refuses the command
    assert args.global_scope is True
    assert args.cache_folders == [folder]


@pytest.mark.parametrize(("extra", "flag"), _PERSONAL_CACHE)
def test_from_cvat_with_cache_folders_refuses_a_personal_cache_option_by_its_own_rule(
    tmp_path: Path, extra: list[str], flag: str
) -> None:
    d1, _ = folders(tmp_path)
    message = refused(tmp_path, standalone(tmp_path), *_t(tmp_path), "--host", _HOST, "--cache-folder", str(d1), *extra)
    assert f"{flag} {_NOT_APPLIED}" in message
    assert "не сочетается с --from-cvat" not in message
    _accepted_by_setup(message, d1)


@pytest.mark.parametrize(("extra", "flag"), _PERSONAL_CACHE)
@pytest.mark.parametrize("named_by", ["flag", "environment"])
def test_from_cvat_on_a_target_with_cache_folders_refuses_a_personal_cache_option_by_its_own_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str], flag: str, named_by: str
) -> None:
    d1, _ = folders(tmp_path)
    d1.mkdir()
    target = team(tmp_path / "team.yaml", cache_folders=[str(d1)])
    if named_by == "flag":
        argv = ["--global", "--global-config", str(target), "--from-cvat", *extra]
    else:
        monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(target))
        argv = ["--global", "--from-cvat", *extra]
    message = refused(tmp_path, standalone(tmp_path), *argv)
    assert f"{flag} {_NOT_APPLIED}" in message
    assert "не сочетается с --from-cvat" not in message
    _accepted_by_setup(message, d1)


@pytest.mark.parametrize(("extra", "flag"), _PERSONAL_CACHE)
def test_from_cvat_without_cache_folders_still_names_the_separate_command_of_a_personal_cache_option(
    tmp_path: Path, extra: list[str], flag: str
) -> None:
    del flag
    target = team(tmp_path / "team.yaml")  # an existing target that lists no folders
    message = refused(tmp_path, standalone(tmp_path), "--global", "--global-config", str(target), "--from-cvat", *extra)
    assert "не сочетается с --from-cvat" in message
    assert _NOT_APPLIED not in message
    # Without folders setup accepts the command the refusal names.
    args = separate_command(message, {"P": "retail", "…": "/d"})
    validate_setup_request(args, attached=True)


def test_from_cvat_personal_cache_option_with_an_unreadable_target_keeps_the_separate_command(tmp_path: Path) -> None:
    target = write_config_yaml(tmp_path / "team.yaml", schema_version=1, cvat={"host": "ftp://x"})  # invalid
    message = refused(
        tmp_path,
        standalone(tmp_path),
        *("--global", "--global-config", str(target), "--from-cvat", "--images-root", "/d"),
    )
    assert "не сочетается с --from-cvat" in message


def test_from_cvat_refusal_comes_before_the_list_check(tmp_path: Path) -> None:
    message = refused(
        tmp_path,
        standalone(tmp_path),
        *("--list", "--global", "--global-config", str(tmp_path / "team.yaml"), "--from-cvat", "--host", _HOST),
    )
    assert "не сочетается с --from-cvat" in message
    assert "только показывает" not in message


def test_from_cvat_refusal_comes_before_reading_the_target(tmp_path: Path) -> None:
    target = write_config_yaml(tmp_path / "team.yaml", schema_version=1, cvat={"host": "ftp://x"})  # invalid
    message = refused(
        tmp_path,
        standalone(tmp_path),
        *("--global", "--global-config", str(target), "--from-cvat", "--username", "bob"),
    )
    assert "не сочетается с --from-cvat" in message


def test_from_cvat_accepts_every_allowed_flag(tmp_path: Path) -> None:
    d1, _ = folders(tmp_path)
    target = tmp_path / "team.yaml"
    _, patch = connected()
    with patch:
        from_cvat(standalone(tmp_path), target, "--host", _HOST, "--organization", _ORG, "--cache-folder", str(d1))
    assert read_config(target)["cache_folders"] == [str(d1)]
