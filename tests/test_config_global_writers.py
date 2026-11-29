"""Writers of the global file and of the personal local overrides."""

import os
import stat
from pathlib import Path

import pytest
import yaml

from cveta2.adapters.config.project import (
    DiscoveredProjects,
    GlobalConfigExistsError,
    SharedConfigConflictError,
    SharedIdentityMismatchError,
    _shared_policy_lock,
    add_discovered_projects,
    attach_existing_project_config,
    create_global_config,
    find_project_key,
    load_global_config,
    load_project_config,
    read_config,
    read_global_file,
    write_local_overrides,
    write_shared_project_fields,
)
from cveta2.domain.managed.models import (
    CvatIdentity,
    ManagedError,
    MigrationRequired,
    ProjectConfig,
    ProjectDefinition,
)
from cveta2.domain.managed.overrides import LocalOverridesDisabledError
from cveta2.domain.models import ProjectInfo
from tests.legacy_layouts import OLD_LAYOUTS, write_layout

_HOST = "https://cvat.example.com"
_ORGANIZATION = "my-team"
_API = "https://classes.example.com/api"
_PUBLICATION: dict[str, object] = {
    "clearml": {"project": "Retail/Datasets", "dataset": "retail-shelves"},
    "api_url": _API,
    "empty_classes": [12, 13],
}


@pytest.fixture(autouse=True)
def _no_global_file_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the personal file alone select the global file in these tests."""
    monkeypatch.delenv("CVETA2_GLOBAL_CONFIG", raising=False)


def write(path: Path, data: dict[str, object]) -> Path:
    """Write test-owned YAML without touching the real user configuration."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def team(
    path: Path,
    *,
    local_overrides: bool | None = True,
    publication: dict[str, object] | None = None,
    datasets: dict[str, object] | None = None,
) -> Path:
    """Write a global file with one ``retail`` project, published only when *publication* is given."""
    retail: dict[str, object] = {"id": 123, "name": "Retail shelves", "sync_root": "s3://my-bucket/images"}
    if publication is not None:
        retail["publication"] = publication
    data: dict[str, object] = {
        "schema_version": 1,
        "cvat": {"host": _HOST, "organization": _ORGANIZATION},
        "projects": {"retail": retail},
        "datasets": datasets or {},
    }
    if local_overrides is not None:
        data["local_overrides"] = local_overrides
    return write(path, data)


def personal(path: Path, reference: Path | None, overrides: dict[str, object] | None = None) -> Path:
    """Write a personal file; versioned and attached to *reference* when one is given."""
    data: dict[str, object] = {"cvat": {"username": "alice", "password": "private"}}
    if reference is not None:
        data = {"schema_version": 1, "global_config": str(reference), **data}
    if overrides is not None:
        data["overrides"] = overrides
    return write(path, data)


def _setup(
    tmp_path: Path,
    *,
    local_overrides: bool | None = True,
    publication: dict[str, object] | None = None,
    datasets: dict[str, object] | None = None,
) -> tuple[Path, Path]:
    global_file = team(
        tmp_path / "team.yaml", local_overrides=local_overrides, publication=publication, datasets=datasets
    )
    return personal(tmp_path / "config.yaml", global_file), global_file


def _publication(cfg: Path) -> object:
    return load_global_config(cfg).projects["retail"].model_dump(mode="json")["publication"]


def test_writer_sets_one_nested_publication_leaf(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path, publication=_PUBLICATION)

    write_shared_project_fields(cfg, {"retail": {"publication.clearml.dataset": "v2"}})

    assert _publication(cfg) == {
        "clearml": {"project": "Retail/Datasets", "dataset": "v2"},
        "api_url": _API,
        "empty_classes": [12, 13],
    }


def test_writer_creates_a_publication_block_from_three_leaves(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path)

    write_shared_project_fields(
        cfg,
        {
            "retail": {
                "publication.clearml.project": "Retail/Datasets",
                "publication.clearml.dataset": "retail-shelves",
                "publication.api_url": _API,
            }
        },
    )

    config = ProjectConfig.model_validate(read_config(global_file))
    publication = config.projects["retail"].publication
    assert publication is not None
    assert (publication.clearml.project, publication.clearml.dataset, publication.api_url) == (
        "Retail/Datasets",
        "retail-shelves",
        _API,
    )


def test_writer_refuses_an_incomplete_publication_block(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path)
    before = global_file.read_bytes()
    with pytest.raises(ManagedError, match="publication"):
        write_shared_project_fields(cfg, {"retail": {"publication.clearml.project": "Retail/Datasets"}})
    assert global_file.read_bytes() == before

    team(global_file, publication=_PUBLICATION)
    before = global_file.read_bytes()
    with pytest.raises(ManagedError, match="publication"):
        write_shared_project_fields(cfg, {"retail": {"publication.api_url": None}})
    assert global_file.read_bytes() == before

    write_shared_project_fields(cfg, {"retail": {"publication": None}})
    assert "publication" not in read_config(global_file)["projects"]["retail"]  # type: ignore[index]


def test_writer_expected_conflict_per_leaf(tmp_path: Path) -> None:
    publication = {**_PUBLICATION, "clearml": {"project": "Retail/Datasets", "dataset": "other"}}
    cfg, global_file = _setup(tmp_path, publication=publication)
    before = global_file.read_bytes()

    with pytest.raises(SharedConfigConflictError):
        write_shared_project_fields(
            cfg,
            {"retail": {"publication.clearml.dataset": "new"}},
            expected={"retail": {"publication.clearml.dataset": "old"}},
        )

    assert global_file.read_bytes() == before


def test_writer_sets_and_unsets_local_overrides(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path, local_overrides=None)

    write_shared_project_fields(cfg, {}, settings={"local_overrides": True})
    assert read_config(global_file)["local_overrides"] is True

    write_shared_project_fields(cfg, {}, settings={"local_overrides": None})
    assert "local_overrides" not in read_config(global_file)


def test_writer_refuses_an_unknown_setting(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path)
    before = global_file.read_bytes()

    with pytest.raises(ManagedError, match=r"cvat\.username"):
        write_shared_project_fields(cfg, {}, settings={"cvat.username": "bob"})

    assert global_file.read_bytes() == before


def test_writer_adds_a_new_project_definition(tmp_path: Path) -> None:
    global_file = write(
        tmp_path / "team.yaml",
        {"schema_version": 1, "cvat": {"host": _HOST, "organization": _ORGANIZATION}, "projects": {}, "datasets": {}},
    )
    cfg = personal(tmp_path / "config.yaml", global_file)

    write_shared_project_fields(cfg, {}, new_projects={"retail": ProjectDefinition(id=123)})
    assert load_global_config(cfg).projects["retail"] == ProjectDefinition(id=123)

    before = global_file.read_bytes()
    with pytest.raises(ManagedError, match="123"):
        write_shared_project_fields(cfg, {}, new_projects={"other": ProjectDefinition(id=123)})
    with pytest.raises(ManagedError, match="retail"):
        write_shared_project_fields(cfg, {}, new_projects={"retail": ProjectDefinition(id=124)})
    assert global_file.read_bytes() == before


def test_writer_changes_a_definition_it_adds_in_the_same_write(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path)

    write_shared_project_fields(
        cfg,
        {"project-321": {"sync_root": "s3://b/n"}},
        new_projects={"project-321": ProjectDefinition(id=321)},
    )

    added = load_global_config(cfg).projects["project-321"]
    assert (added.id, added.sync_root) == (321, "s3://b/n")


def test_writer_writes_an_unattached_file_by_explicit_path(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml", local_overrides=None)
    cfg = personal(tmp_path / "config.yaml", None)
    before = cfg.read_bytes()

    write_shared_project_fields(cfg, {}, settings={"local_overrides": True}, global_path=global_file)

    assert read_config(global_file)["local_overrides"] is True
    assert cfg.read_bytes() == before


def test_find_project_key_by_key_name_or_id(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path)
    config = load_global_config(cfg)

    assert [find_project_key(config, spec) for spec in ("retail", "Retail shelves", "123")] == [
        "retail",
        None,
        "retail",
    ]
    assert find_project_key(config, "999") is None


def test_find_project_key_ignores_duplicate_legacy_names() -> None:
    config = ProjectConfig.model_validate(
        {
            "cvat": {"host": _HOST, "organization": _ORGANIZATION},
            "projects": {"a": {"id": 1, "name": "Shelves"}, "b": {"id": 2, "name": "Shelves"}},
        }
    )

    assert find_project_key(config, "Shelves") is None
    assert config.key_for_id(2) == "b"


def test_create_global_config_writes_switch_on_and_attaches(tmp_path: Path) -> None:
    cfg = personal(tmp_path / "config.yaml", None)
    global_file = tmp_path / "shared" / "team.yaml"
    identity = CvatIdentity(host=_HOST, organization=_ORGANIZATION)
    previous = os.umask(0o022)
    try:
        assert create_global_config(cfg, global_file, identity) == global_file.resolve()
    finally:
        os.umask(previous)

    assert read_config(global_file) == {
        "schema_version": 1,
        "local_overrides": True,
        "cvat": {"host": _HOST, "organization": _ORGANIZATION},
        "projects": {},
        "datasets": {},
    }
    assert global_file.stat().st_mode & 0o777 == 0o644
    assert read_config(cfg)["global_config"] == str(global_file.resolve())
    assert [p.name for p in global_file.parent.iterdir()] == ["team.yaml"]

    before = global_file.read_bytes()
    with pytest.raises(ManagedError, match="--global-config"):
        create_global_config(cfg, global_file, identity)
    assert global_file.read_bytes() == before


def test_create_global_config_removes_the_file_on_identity_mismatch(tmp_path: Path) -> None:
    cfg = write(
        tmp_path / "config.yaml",
        {"cvat": {"host": "https://other.example.com", "organization": _ORGANIZATION, "username": "alice"}},
    )
    global_file = tmp_path / "team.yaml"
    before = cfg.read_bytes()

    with pytest.raises(SharedIdentityMismatchError):
        create_global_config(cfg, global_file, CvatIdentity(host=_HOST, organization=_ORGANIZATION))

    assert not global_file.exists()
    assert cfg.read_bytes() == before


def test_create_global_config_writes_definitions_and_cache_folders(tmp_path: Path) -> None:
    cfg = personal(tmp_path / "config.yaml", None)
    global_file = tmp_path / "team.yaml"
    folders = ["/mnt/disk01/cveta2-cache", "/mnt/disk02/cveta2-cache"]
    projects = {"retail": ProjectDefinition(id=7), "project-9": ProjectDefinition(id=9)}
    identity = CvatIdentity(host=_HOST, organization=_ORGANIZATION)
    create_global_config(cfg, global_file, identity, projects=projects, cache_folders=folders)
    written = read_global_file(global_file)
    assert written.projects == projects
    assert written.cache_folders == folders
    assert written.local_overrides is True
    assert read_config(cfg)["global_config"] == str(global_file.resolve())


def test_create_global_config_drops_a_differing_personal_address_when_asked(tmp_path: Path) -> None:
    cfg = write(
        tmp_path / "config.yaml",
        {"cvat": {"host": "https://other.example.com", "organization": "x", "username": "alice"}},
    )
    global_file = tmp_path / "team.yaml"
    create_global_config(cfg, global_file, CvatIdentity(host=_HOST), drop_personal_address=True)
    assert read_config(cfg)["cvat"] == {"username": "alice"}
    assert global_file.is_file()


def test_attach_drops_a_differing_personal_address_when_asked(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    cfg = write(tmp_path / "config.yaml", {"cvat": {"host": "https://other.example.com", "username": "alice"}})
    attach_existing_project_config(cfg, global_file, drop_personal_address=True)
    assert read_config(cfg)["cvat"] == {"username": "alice"}


def test_create_global_config_on_an_existing_path_raises_the_exists_error(tmp_path: Path) -> None:
    cfg = personal(tmp_path / "config.yaml", None)
    global_file = team(tmp_path / "team.yaml")
    before = global_file.read_bytes()
    with pytest.raises(GlobalConfigExistsError, match="--global-config"):
        create_global_config(cfg, global_file, CvatIdentity(host=_HOST))
    assert global_file.read_bytes() == before


def test_create_global_config_that_loses_the_race_raises_the_exists_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = personal(tmp_path / "config.yaml", None)
    global_file = tmp_path / "team.yaml"

    def racer(_source: object, destination: object) -> None:
        Path(str(destination)).write_bytes(b"racer")
        raise FileExistsError(destination)

    monkeypatch.setattr("cveta2.adapters.config.project.os.link", racer)
    with pytest.raises(GlobalConfigExistsError):
        create_global_config(cfg, global_file, CvatIdentity(host=_HOST))
    assert global_file.read_bytes() == b"racer"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["config.yaml", "team.yaml"]


def test_create_global_config_keeps_a_file_another_run_extended_before_the_attach_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = personal(tmp_path / "config.yaml", None)
    global_file = tmp_path / "team.yaml"
    identity = CvatIdentity(host=_HOST, organization=_ORGANIZATION)

    def extended_then_refused(_personal_path: Path, project_path: Path, **_options: object) -> Path:
        listed = [ProjectInfo(id=7, name="a"), ProjectInfo(id=42, name="b")]
        assert add_discovered_projects(project_path, listed, identity=identity).written is True
        raise ManagedError("attach refused")

    monkeypatch.setattr("cveta2.adapters.config.project.attach_existing_project_config", extended_then_refused)
    with pytest.raises(ManagedError):
        create_global_config(cfg, global_file, identity, projects={"a": ProjectDefinition(id=7)})
    assert global_file.is_file()
    assert sorted(project.id for project in read_global_file(global_file).projects.values()) == [7, 42]


def test_read_global_file_never_reads_the_personal_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    global_file = team(tmp_path / "team.yaml")
    (tmp_path / "old").mkdir()
    monkeypatch.setenv("CVETA2_CONFIG", str(write_layout(tmp_path / "old", OLD_LAYOUTS["v0.1.0"])))
    assert read_global_file(global_file).cvat.host == _HOST
    with pytest.raises(MigrationRequired):
        load_global_config(None, global_file)


def test_read_global_file_names_the_invalid_field(tmp_path: Path) -> None:
    global_file = write(tmp_path / "team.yaml", {"schema_version": 1, "cvat": {"host": "ftp://x"}})
    with pytest.raises(ManagedError) as caught:
        read_global_file(global_file)
    assert str(global_file) in str(caught.value)
    assert "fields: cvat.host" in str(caught.value)


_IDENTITY = CvatIdentity(host=_HOST, organization=_ORGANIZATION)


def _listed(*projects: tuple[int, str]) -> list[ProjectInfo]:
    return [ProjectInfo(id=project_id, name=name) for project_id, name in projects]


def test_add_discovered_projects_adds_only_missing_ids(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml", local_overrides=None)
    listed = _listed((123, "Retail shelves"), (124, "retail"), (5, "Bulk 2"))
    result = add_discovered_projects(global_file, listed, identity=_IDENTITY)
    assert result == DiscoveredProjects(
        path=global_file.resolve(), added=("project-5", "project-124"), present=1, written=True, folders_replaced=False
    )
    written = read_config(global_file)
    projects = read_global_file(global_file).projects
    assert sorted(projects) == ["project-124", "project-5", "retail"]
    assert projects["retail"].sync_root == "s3://my-bucket/images"
    assert written["cvat"] == {"host": _HOST, "organization": _ORGANIZATION}
    assert "local_overrides" not in written


def test_add_discovered_projects_without_changes_does_not_write(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    before = global_file.read_bytes()
    inode = global_file.stat().st_ino
    result = add_discovered_projects(global_file, _listed((123, "x")), identity=_IDENTITY)
    assert (result.added, result.present, result.written) == ((), 1, False)
    assert global_file.read_bytes() == before
    assert global_file.stat().st_ino == inode


def test_add_discovered_projects_refuses_while_another_writer_holds_the_lock(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    before = global_file.read_bytes()
    with (
        _shared_policy_lock(global_file.resolve()),
        pytest.raises(SharedConfigConflictError, match="another writer may be active"),
    ):
        add_discovered_projects(global_file, _listed((5, "new")), identity=_IDENTITY)
    assert global_file.read_bytes() == before


def test_add_discovered_projects_keys_an_empty_name_by_id(tmp_path: Path) -> None:
    result = add_discovered_projects(team(tmp_path / "team.yaml"), _listed((55, "")), identity=_IDENTITY)
    assert result.added == ("project-55",)


def test_add_discovered_projects_replaces_cache_folders_only_when_given(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    first, second = ["/mnt/disk01/cveta2-cache"], ["/mnt/disk02/cveta2-cache"]
    results = [
        add_discovered_projects(global_file, [], identity=_IDENTITY, cache_folders=folders)
        for folders in (first, None, first, second)
    ]
    assert [result.folders_replaced for result in results] == [True, False, False, True]
    assert [result.written for result in results] == [True, False, False, True]
    assert read_config(global_file)["cache_folders"] == second


def test_add_discovered_projects_refuses_another_cvat_address(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    before = global_file.read_bytes()
    other = CvatIdentity(host="https://other.example.com", organization=_ORGANIZATION)
    with pytest.raises(SharedConfigConflictError, match="differs from the address this command listed"):
        add_discovered_projects(global_file, _listed((5, "new")), identity=other)
    assert global_file.read_bytes() == before


def test_add_discovered_projects_never_reads_the_personal_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    global_file = team(tmp_path / "team.yaml")
    (tmp_path / "old").mkdir()
    monkeypatch.setenv("CVETA2_CONFIG", str(write_layout(tmp_path / "old", OLD_LAYOUTS["v0.1.0"])))
    assert add_discovered_projects(global_file, _listed((5, "new")), identity=_IDENTITY).written is True


def test_add_discovered_projects_on_a_missing_file_creates_no_lock(tmp_path: Path) -> None:
    with pytest.raises(ManagedError) as caught:
        add_discovered_projects(tmp_path / "team.yaml", _listed((5, "new")), identity=_IDENTITY)
    assert type(caught.value) is ManagedError
    assert "FileNotFoundError" in str(caught.value)
    assert sorted(path.name for path in tmp_path.iterdir()) == []


def test_lock_follows_the_mode_of_a_file_created_after_a_run_on_its_missing_path(tmp_path: Path) -> None:
    with pytest.raises(ManagedError):
        add_discovered_projects(tmp_path / "team.yaml", _listed((5, "new")), identity=_IDENTITY)
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o664)
    previous = os.umask(0o077)
    try:
        assert add_discovered_projects(global_file, _listed((5, "new")), identity=_IDENTITY).written is True
    finally:
        os.umask(previous)
    lock = global_file.with_name(f".{global_file.name}.lock").stat()
    assert stat.S_IMODE(lock.st_mode) == 0o664
    assert lock.st_gid == global_file.stat().st_gid


def test_add_discovered_projects_gives_a_new_lock_the_mode_and_group_of_the_file(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o664)
    previous = os.umask(0o077)
    try:
        assert add_discovered_projects(global_file, _listed((5, "new")), identity=_IDENTITY).written is True
    finally:
        os.umask(previous)
    lock = global_file.with_name(f".{global_file.name}.lock").stat()
    assert stat.S_IMODE(lock.st_mode) == 0o664
    assert lock.st_gid == global_file.stat().st_gid
    assert stat.S_IMODE(global_file.stat().st_mode) == 0o664


def test_add_discovered_projects_keeps_local_overrides_and_datasets(tmp_path: Path) -> None:
    dataset: dict[str, object] = {
        "sources": [{"name": "src", "type": "cvat", "project": "retail"}],
        "clearml": {"project": "P", "dataset": "D"},
        "api_url": _API,
    }
    global_file = team(tmp_path / "team.yaml", datasets={"ds": dataset})
    before = read_global_file(global_file)
    assert list(before.datasets) == ["ds"]
    result = add_discovered_projects(global_file, _listed((5, "new")), identity=_IDENTITY)
    assert result.written is True
    after = read_global_file(global_file)
    assert after.local_overrides is True
    assert after.datasets == before.datasets
    assert after.projects["retail"] == before.projects["retail"]
    assert sorted(after.projects) == ["new", "retail"]


def test_add_discovered_projects_with_nothing_to_add_accepts_a_read_only_file(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o444)
    before = global_file.read_bytes()
    # The first run creates the lock; the second has to open that lock again.
    for _run in range(2):
        result = add_discovered_projects(global_file, _listed((123, "x")), identity=_IDENTITY)
        assert (result.added, result.present, result.written) == ((), 1, False)
    assert global_file.read_bytes() == before


def test_lock_of_a_read_only_global_file_stays_writable_for_its_owner(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o444)
    add_discovered_projects(global_file, _listed((123, "x")), identity=_IDENTITY)
    lock = global_file.with_name(f".{global_file.name}.lock")
    assert stat.S_IMODE(lock.stat().st_mode) == 0o644


def test_add_discovered_projects_writes_again_after_a_read_only_file_is_made_writable(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o444)
    add_discovered_projects(global_file, _listed((123, "x")), identity=_IDENTITY)
    global_file.chmod(0o644)
    result = add_discovered_projects(global_file, _listed((123, "x"), (124, "new")), identity=_IDENTITY)
    assert (result.added, result.written) == (("new",), True)
    assert sorted(read_global_file(global_file).projects) == ["new", "retail"]


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
def test_a_lock_that_cannot_be_opened_is_named_with_what_to_do(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    lock = global_file.with_name(f".{global_file.name}.lock")
    # The lock an older version left beside a read-only global file.
    lock.write_bytes(b"0")
    lock.chmod(0o444)
    before = global_file.read_bytes()
    with pytest.raises(ManagedError) as caught:
        add_discovered_projects(global_file, _listed((124, "new")), identity=_IDENTITY)
    assert str(lock) in str(caught.value)
    assert "PermissionError" in str(caught.value)
    assert "remove it" in str(caught.value)
    assert global_file.read_bytes() == before


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
def test_a_lock_that_cannot_be_created_is_not_called_a_lock_to_remove(tmp_path: Path) -> None:
    directory = tmp_path / "team"
    directory.mkdir()
    global_file = team(directory / "team.yaml")
    lock = global_file.with_name(f".{global_file.name}.lock")
    directory.chmod(0o555)
    try:
        with pytest.raises(ManagedError) as caught:
            add_discovered_projects(global_file, _listed((124, "new")), identity=_IDENTITY)
    finally:
        directory.chmod(0o755)
    assert str(lock) in str(caught.value)
    assert "PermissionError" in str(caught.value)
    # There is no lock file: nothing to fix or remove.
    assert not lock.exists()
    assert "remove it" not in str(caught.value)


def test_read_global_file_names_a_rule_of_the_whole_file_without_its_value(tmp_path: Path) -> None:
    publication: dict[str, object] = {
        "clearml": {"project": "SENTINEL-PROJECT", "dataset": "SENTINEL-DATASET"},
        "api_url": _API,
    }
    duplicate = {"sources": [{"name": "src", "type": "cvat", "project": "retail"}], **publication}
    unknown = {
        "sources": [{"name": "src", "type": "cvat", "project": "SENTINEL-KEY"}],
        "clearml": {"project": "P", "dataset": "D"},
        "api_url": _API,
    }
    cases = {
        "ClearML destination pairs must be unique": duplicate,
        "Unknown shared project in a dataset source": unknown,
    }
    for rule, dataset in cases.items():
        global_file = team(tmp_path / "team.yaml", publication=publication, datasets={"ds": dataset})
        with pytest.raises(ManagedError) as caught:
            read_global_file(global_file)
        assert str(global_file) in str(caught.value)
        assert str(caught.value).endswith(rule)
        assert "SENTINEL" not in str(caught.value)


def test_write_local_overrides_writes_only_the_personal_file(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path, publication=_PUBLICATION)
    before = global_file.read_bytes()

    write_local_overrides(cfg, "retail", {"publication.clearml.dataset": "mine"})
    assert read_config(cfg)["overrides"] == {"projects": {"retail": {"publication": {"clearml": {"dataset": "mine"}}}}}

    write_local_overrides(cfg, "retail", {"publication.clearml.dataset": None})
    assert "overrides" not in read_config(cfg)
    assert global_file.read_bytes() == before


def test_write_local_overrides_refused_when_switch_off(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path, local_overrides=None, publication=_PUBLICATION)
    before = cfg.read_bytes()

    with pytest.raises(LocalOverridesDisabledError, match="cveta2 setup --global --local-overrides on"):
        write_local_overrides(cfg, "retail", {"publication.clearml.dataset": "mine"})

    assert cfg.read_bytes() == before


def test_removing_an_override_works_when_switch_off(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml", local_overrides=None, publication=_PUBLICATION)
    overrides: dict[str, object] = {"projects": {"retail": {"publication": {"clearml": {"dataset": "mine"}}}}}
    cfg = personal(tmp_path / "config.yaml", global_file, overrides)

    write_local_overrides(cfg, "retail", {"publication.clearml.dataset": None})

    assert "overrides" not in read_config(cfg)
    assert read_config(cfg)["global_config"] == str(global_file)


@pytest.mark.parametrize(
    "changes",
    [
        {"ignore": []},
        {"id": 1},
        {"sync_root": "s3://x/y"},
        {"ignored_prefix": "a/"},
        {"task_cache_s3": "s3://x/c"},
    ],
)
def test_write_local_overrides_refuses_a_team_only_field(tmp_path: Path, changes: dict[str, object]) -> None:
    cfg, _ = _setup(tmp_path, publication=_PUBLICATION)
    before = cfg.read_bytes()

    with pytest.raises(ManagedError, match="Локально переопределяются только настройки публикации"):
        write_local_overrides(cfg, "retail", changes)

    assert cfg.read_bytes() == before


def test_write_local_overrides_refuses_an_unknown_project(tmp_path: Path) -> None:
    cfg, _ = _setup(tmp_path, publication=_PUBLICATION)
    before = cfg.read_bytes()

    with pytest.raises(ManagedError, match="Нет описания проекта other"):
        write_local_overrides(cfg, "other", {"publication.clearml.dataset": "mine"})

    assert cfg.read_bytes() == before


def test_removing_an_override_of_a_project_no_longer_in_the_global_file(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml", publication=_PUBLICATION)
    overrides: dict[str, object] = {"projects": {"gone": {"publication": {"clearml": {"dataset": "mine"}}}}}
    cfg = personal(tmp_path / "config.yaml", global_file, overrides)
    with pytest.raises(ManagedError, match="gone"):
        load_project_config(cfg)

    write_local_overrides(cfg, "gone", {"publication.clearml.dataset": None})

    assert "overrides" not in read_config(cfg)
    assert load_project_config(cfg).projects["retail"].publication is not None


def test_override_write_that_collides_is_refused_before_writing(tmp_path: Path) -> None:
    shelves = {
        "sources": [{"name": "retail", "type": "cvat", "project": "retail"}],
        "api_url": _API,
        "clearml": {"project": "Retail/Datasets", "dataset": "retail-shelves-alice"},
    }
    publication: dict[str, object] = {
        "clearml": {"project": "Retail/Datasets", "dataset": "retail-shelves"},
        "api_url": _API,
    }
    cfg, _ = _setup(tmp_path, publication=publication, datasets={"shelves": shelves})
    before = cfg.read_bytes()

    with pytest.raises(ManagedError, match="ClearML destination pairs must be unique") as caught:
        write_local_overrides(cfg, "retail", {"publication.clearml.dataset": "retail-shelves-alice"})

    # The refusal names the rule, never the ClearML names (ADR 0004).
    assert "retail-shelves" not in str(caught.value)
    assert "Retail/Datasets" not in str(caught.value)
    assert cfg.read_bytes() == before
