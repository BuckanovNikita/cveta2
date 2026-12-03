"""Strict configuration ownership and the refusal of older personal layouts."""

import multiprocessing
import os
import stat
from collections.abc import Callable
from multiprocessing.connection import Connection as ProcessConnection
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from cveta2.adapters.config import project as project_config
from cveta2.adapters.config.project import (
    SharedConfigConflictError,
    load_global_config,
    project_config_path,
    read_config,
    read_global_file,
)
from cveta2.adapters.config.settings import (
    CacheConfig,
    CacheProjectSettings,
    CvatConfig,
    IgnoreConfig,
    SyncRootsConfig,
)
from cveta2.domain.configuration.models import (
    ConfigurationError,
    MigrationRequired,
    ProjectConfig,
)
from tests.helpers import write_split_config_yaml


def write(path: Path, data: dict[str, object]) -> Path:
    """Write test-owned YAML without touching the real user configuration."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def shared(path: Path, host: str = "https://cvat.example") -> Path:
    """One project exposes every shared policy category."""
    return write(
        path,
        {
            "schema_version": 1,
            "cvat": {"host": host, "organization": "team"},
            "projects": {
                "main": {
                    "id": 7,
                    "name": "Main project",
                    "sync_root": "s3://bucket/images",
                    "ignored_prefix": "images/",
                    "task_cache_s3": "s3://bucket/cache",
                    "ignore": [{"id": 4, "name": "old"}],
                }
            },
        },
    )


def personal(path: Path, reference: Path) -> Path:
    """Only local/authentication fields are present in a versioned personal file."""
    return write(
        path,
        {
            "schema_version": 2,
            "global_config": str(reference),
            "cvat": {"username": "alice", "password": "private"},
        },
    )


def legacy(path: Path) -> Path:
    """Supply real identities for legacy name mappings through the discovery cache."""
    write(
        path.parent / "projects.yaml",
        {"organizations": [{"slug": "team", "projects": [{"id": 7, "name": "Main project"}]}]},
    )
    return write(
        path,
        {
            "cvat": {
                "host": "https://cvat.example",
                "organization": "team",
                "username": "alice",
                "password": "private",
            },
            "sync_roots": {"Main project": "s3://bucket/images"},
            "ignore": {"Main project": [4]},
            "image_cache": {"Main project": "/local/images"},
            "cache": {
                "tasks_root": "/local/tasks",
                "projects": {
                    "Main project": {
                        "images_root": "/local/override",
                        "ignored_prefix": "images/",
                        "task_cache_s3": "s3://bucket/cache",
                    }
                },
            },
        },
    )


def test_selection_precedence_and_relative_saved_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Selection chooses one file, not a merge, and saved paths are anchored."""
    saved = shared(tmp_path / "saved.yaml")
    env = shared(tmp_path / "env.yaml", "https://env.example")
    explicit = shared(tmp_path / "explicit.yaml", "https://explicit.example")
    cfg = personal(tmp_path / "personal.yaml", Path("saved.yaml"))
    monkeypatch.delenv("CVETA2_GLOBAL_CONFIG", raising=False)
    assert project_config_path(cfg) == saved
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(env))
    assert load_global_config(cfg).cvat.host == "https://env.example"
    assert load_global_config(cfg, explicit).cvat.host == "https://explicit.example"
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(tmp_path / "missing.yaml"))
    with pytest.raises(ConfigurationError, match="Cannot read"):
        load_global_config(cfg)


@pytest.mark.parametrize(
    "fields",
    [
        {"sync_roots": {"main": "bad"}},
        {"cvat": {"host": "https://other"}},
        {"cache": {"projects": {"main": {"ignored_prefix": "bad"}}}},
        {"overrides": {"projects": {"main": {"publication": {"clearml": {"dataset": "personal"}}}}}},
    ],
)
def test_personal_cannot_override_shared(tmp_path: Path, fields: dict[str, object]) -> None:
    """Shared ownership is enforced before resolving effective settings."""
    target = shared(tmp_path / "shared.yaml")
    cfg = write(
        tmp_path / "personal.yaml",
        {"schema_version": 2, "global_config": str(target), "cvat": {}, **fields},
    )
    with pytest.raises(ConfigurationError, match="cveta2 setup"):
        CvatConfig.load(cfg)


def test_shared_identity_and_policy_readers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Existing readers receive team policy and personal credentials."""
    target = shared(tmp_path / "shared.yaml")
    cfg = personal(tmp_path / "personal.yaml", target)
    monkeypatch.delenv("CVAT_HOST", raising=False)
    monkeypatch.delenv("CVAT_ORGANIZATION", raising=False)
    effective = CvatConfig.load(cfg)
    assert (
        effective.host,
        effective.organization,
        effective.username,
        effective.password,
    ) == ("https://cvat.example", "team", "alice", "private")
    assert SyncRootsConfig.load(cfg).get_root("main") == "s3://bucket/images"
    assert IgnoreConfig.load(cfg).get_ignored_tasks("main") == [4]
    cache = CacheConfig.load(cfg).for_project("main")
    assert cache.ignored_prefix == "images/"
    assert cache.task_cache_s3 == "s3://bucket/cache"
    monkeypatch.setenv("CVAT_HOST", "https://wrong.example")
    assert CvatConfig.load(cfg).host == "https://cvat.example"


def test_team_policy_write_leaves_personal_configuration_unchanged(
    tmp_path: Path,
) -> None:
    """No explicit policy operation manufactures a personal shadow setting."""
    target = shared(tmp_path / "shared.yaml")
    cfg = personal(tmp_path / "personal.yaml", target)
    original = cfg.read_bytes()
    roots = SyncRootsConfig.load(cfg)
    roots.projects["main"] = "s3://bucket/new"
    roots.save(cfg)
    assert load_global_config(cfg).projects["main"].sync_root == "s3://bucket/new"
    assert cfg.read_bytes() == original
    target.chmod(0o444)
    roots.projects["main"] = "s3://bucket/blocked"
    with pytest.raises(ConfigurationError, match="read-only"):
        roots.save(cfg)


def test_mixed_legacy_requires_migration_and_duplicate_yaml_rejected(
    tmp_path: Path,
) -> None:
    """Legacy policies cannot bypass migration; YAML must be unambiguous."""
    cfg = legacy(tmp_path / "personal.yaml")
    with pytest.raises(MigrationRequired, match="cveta2 setup"):
        CvatConfig.load(cfg)
    shared_file = tmp_path / "duplicate.yaml"
    shared_file.write_text("schema_version: 1\nschema_version: 1\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="unique"):
        read_global_file(shared_file)


@pytest.mark.parametrize(
    "document",
    [
        "cvat: {password: DO_NOT_LOG_SECRET, password: duplicate}\n",
        "ignore: [{7: DO_NOT_LOG_SECRET}]\n",
        "cvat: &recursive {password: DO_NOT_LOG_SECRET, nested: *recursive}\n",
        "ignore: &recursive [DO_NOT_LOG_SECRET, *recursive]\n",
    ],
    ids=["nested-duplicate", "sequence-non-string-key", "recursive-mapping", "recursive-sequence"],
)
def test_config_rejects_ambiguous_or_recursive_nested_yaml(tmp_path: Path, document: str) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(document, encoding="utf-8")
    before = config.read_bytes()

    with pytest.raises(ConfigurationError) as caught:
        read_config(config)

    assert str(config) in str(caught.value)
    assert "DO_NOT_LOG_SECRET" not in str(caught.value)
    assert config.read_bytes() == before


def test_config_accepts_reused_nonrecursive_yaml_aliases(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("first: &shared {name: cat}\nsecond: *shared\n", encoding="utf-8")

    assert read_config(config) == {"first": {"name": "cat"}, "second": {"name": "cat"}}


@pytest.mark.parametrize("mode", [0o664, 0o640, 0o660])
def test_shared_policy_edits_preserve_permissions(tmp_path: Path, mode: int) -> None:
    """An atomic policy edit preserves existing group access and ownership."""
    target = shared(tmp_path / "shared.yaml")
    cfg = personal(tmp_path / "personal.yaml", target)
    target.chmod(mode)
    group = target.stat().st_gid
    roots = SyncRootsConfig.load(cfg)
    roots.projects["main"] = "s3://bucket/revised"
    roots.save(cfg)
    assert target.stat().st_mode & 0o777 == mode
    assert target.stat().st_gid == group
    assert load_global_config(cfg).projects["main"].sync_root == "s3://bucket/revised"


@pytest.mark.skipif(os.name != "posix", reason="POSIX supplementary group ownership")
def test_shared_policy_edit_preserves_a_different_team_group(tmp_path: Path) -> None:
    target = shared(tmp_path / "shared.yaml")
    groups = set(os.getgroups()) - {target.stat().st_gid}
    if not groups:
        pytest.skip("No supplementary group differs from the destination directory's group")
    team_group = min(groups)
    os.chown(target, -1, team_group)
    target.chmod(0o660)
    cfg = personal(tmp_path / "personal.yaml", target)
    roots = SyncRootsConfig.load(cfg)
    roots.projects["main"] = "s3://bucket/team"

    roots.save(cfg)

    assert target.stat().st_gid == team_group
    assert stat.S_IMODE(target.stat().st_mode) == 0o660
    assert load_global_config(cfg).projects["main"].sync_root == "s3://bucket/team"


def test_shared_policy_save_without_posix_ownership_capabilities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the Windows ownership guard with real IO, not native Windows locking."""
    target = shared(tmp_path / "shared.yaml")
    cfg = personal(tmp_path / "personal.yaml", target)
    mode = stat.S_IMODE(target.stat().st_mode)
    roots = SyncRootsConfig.load(cfg)
    roots.projects["main"] = "s3://bucket/windows"
    windows_os = SimpleNamespace(
        name="nt",
        environ=os.environ,
        O_RDWR=os.O_RDWR,
        O_WRONLY=os.O_WRONLY,
        O_CREAT=os.O_CREAT,
        O_EXCL=os.O_EXCL,
        SEEK_SET=os.SEEK_SET,
        open=os.open,
        close=os.close,
        fstat=os.fstat,
        write=os.write,
        lseek=os.lseek,
        fdopen=os.fdopen,
        fsync=os.fsync,
    )
    monkeypatch.setattr(project_config, "os", windows_os)

    roots.save(cfg)

    assert stat.S_IMODE(target.stat().st_mode) == mode
    assert load_global_config(cfg).projects["main"].sync_root == "s3://bucket/windows"


def test_explicit_shared_path_overrides_a_stale_saved_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All explicit loaders use the same selected file without environment edits."""
    target = shared(tmp_path / "shared.yaml")
    cfg = personal(tmp_path / "personal.yaml", tmp_path / "missing.yaml")
    monkeypatch.delenv("CVETA2_GLOBAL_CONFIG", raising=False)
    before = cfg.read_bytes()
    assert CvatConfig.load(cfg, project_path=target).host == "https://cvat.example"
    assert CacheConfig.load(cfg, project_path=target).for_project("Renamed", 7).task_cache_s3 == "s3://bucket/cache"
    assert cfg.read_bytes() == before
    assert "CVETA2_GLOBAL_CONFIG" not in os.environ


# ---------------------------------------------------------------------------
# Shared policy writers: registry keys and cache policy ownership
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["sync", "ignore", "cache"])
def test_shared_policy_writers_reject_unknown_registry_keys(tmp_path: Path, kind: str) -> None:
    """A rejected edit names the unknown source and leaves both files untouched."""
    personal = write_split_config_yaml(tmp_path / "personal.yaml", project_ids={"Friendly project": 7})
    shared = personal.with_name("personal-projects.yaml")
    before = personal.read_bytes(), shared.read_bytes()
    config: SyncRootsConfig | IgnoreConfig | CacheConfig
    if kind == "sync":
        config = SyncRootsConfig(projects={"unknown-project": "s3://bucket/new"})
    elif kind == "ignore":
        config = IgnoreConfig()
        config.add_task("unknown-project", 42, "ignored")
    else:
        config = CacheConfig(projects={"unknown-project": CacheProjectSettings(ignored_prefix="raw/")})
    with pytest.raises(ConfigurationError, match="unknown-project"):
        config.save(personal)
    assert (personal.read_bytes(), shared.read_bytes()) == before


def test_shared_policy_writers_accept_registry_key_alias(tmp_path: Path) -> None:
    """Both shared policy types accept stable keys when display names differ."""
    personal = write_split_config_yaml(tmp_path / "personal.yaml", project_ids={"Friendly project": 7})
    SyncRootsConfig(projects={"project-7": "s3://bucket/new"}).save(personal)
    ignored = IgnoreConfig()
    ignored.add_task("project-7", 42, "ignored")
    ignored.save(personal)
    project = load_global_config(personal).projects["project-7"]
    assert project.sync_root == "s3://bucket/new"
    assert project.ignore[0]["id"] == 42


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda root: CacheConfig(images_root=root), id="cache-images-root"),  # type: ignore[call-arg]
        pytest.param(lambda root: CacheConfig(tasks_root=root), id="cache-tasks-root"),  # type: ignore[call-arg]
        pytest.param(
            lambda root: CacheConfig.model_validate(
                {"projects": {"main": {"ignored_prefix": "raw/", "tasks_root": root}}}
            ),
            id="project-tasks-root",
        ),
        pytest.param(
            lambda root: CacheConfig(
                projects={"main": CacheProjectSettings(ignored_prefix="raw/", images_root=root)}  # type: ignore[call-arg]
            ),
            id="project-images-root",
        ),
        pytest.param(lambda root: CacheProjectSettings(ignored_prefx=str(root)), id="misspelt-policy"),  # type: ignore[call-arg]
    ],
)
def test_a_cache_directory_or_unknown_cache_setting_is_refused(tmp_path: Path, build: Callable[[Path], object]) -> None:
    """Cache directories come only from ``cache_folders``; a removed or misspelt keyword fails loudly."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        build(tmp_path / "images")


@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings:UserWarning")
def test_save_refuses_an_unvalidated_cache_directory_entry(tmp_path: Path) -> None:
    """A raw mapping assigned into ``projects`` skips validation, so ``save`` refuses its extra key."""
    team = shared(tmp_path / "team.yaml")
    cfg = personal(tmp_path / "personal.yaml", team)
    before = cfg.read_bytes(), team.read_bytes()
    cache = CacheConfig.load(cfg)
    cache.projects["main"] = {"ignored_prefix": "raw/", "tasks_root": str(tmp_path / "tasks")}  # type: ignore[assignment]

    with pytest.raises(ConfigurationError, match="global cache_folders"):
        cache.save(cfg)

    assert (cfg.read_bytes(), team.read_bytes()) == before


def test_cache_policy_round_trip_through_the_team_file(tmp_path: Path) -> None:
    """Strict cache models still load, edit and save the team-owned cache policy."""
    team = shared(tmp_path / "team.yaml")
    cfg = personal(tmp_path / "personal.yaml", team)
    personal_before = cfg.read_bytes()
    cache = CacheConfig.load(cfg)
    cache.projects["main"] = cache.for_project("main").model_copy(update={"ignored_prefix": "raw/"})

    cache.save(cfg)

    reloaded = CacheConfig.load(cfg).for_project("main")
    assert (reloaded.ignored_prefix, reloaded.task_cache_s3) == ("raw/", "s3://bucket/cache")
    assert read_global_file(team).projects["main"].ignored_prefix == "raw/"
    assert cfg.read_bytes() == personal_before


# ---------------------------------------------------------------------------
# Shared identity and credential load/save boundaries
# ---------------------------------------------------------------------------


def shared_personal(path: Path) -> Path:
    """Create an explicit shared identity with independently owned credentials."""
    return write_split_config_yaml(
        path,
        project_ids={"Source": 71},
        cvat={
            "host": "https://shared.example",
            "organization": "team",
            "username": "old-user",
            "password": "old-password",
        },
    )


@pytest.mark.parametrize("organization", ["team", "other-team"])
def test_shared_loader_ignores_environment_organization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, organization: str
) -> None:
    """Retired identity inputs leave credentials and timeout functional."""
    path = shared_personal(tmp_path / "personal.yaml")
    monkeypatch.setenv("CVAT_HOST", "https://shared.example/")
    monkeypatch.setenv("CVAT_ORGANIZATION", organization)
    monkeypatch.setenv("CVAT_USERNAME", "env-user")
    monkeypatch.setenv("CVAT_PASSWORD", "env-password")
    monkeypatch.setenv("CVETA2_DATA_TIMEOUT", "7.5")
    config = CvatConfig.load(path)
    assert config.host == "https://shared.example"
    assert config.organization == "team"
    assert config.username == "env-user"
    assert config.password == "env-password"
    assert config.request_timeout == 7.5


@pytest.mark.parametrize("section", ["sync", "ignore", "ignored_prefix", "task_cache_s3"])
def test_new_policy_save_requires_attached_shared_file(tmp_path: Path, section: str) -> None:
    """Policy writers cannot manufacture a fresh personal policy section."""
    path = tmp_path / "personal.yaml"
    config: SyncRootsConfig | IgnoreConfig | CacheConfig
    if section == "sync":
        config = SyncRootsConfig(projects={"Source": "s3://bucket/images"})
    elif section == "ignore":
        config = IgnoreConfig()
        config.add_task("Source", 73, "ignored")
    else:
        settings = CacheProjectSettings.model_validate({section: "s3://bucket/images"})
        config = CacheConfig(projects={"Source": settings})
    with pytest.raises(ConfigurationError) as error:
        config.save(path)
    assert "cveta2 setup" in str(error.value)
    assert not path.exists()


# ---------------------------------------------------------------------------
# Load-time validation of S3 roots
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["task_cache_s3", "sync_root"])
@pytest.mark.parametrize("value", ["s3://", "s3:///DO_NOT_LOG", "/", "   ", ""])
def test_shared_malformed_s3_root_is_rejected_at_load(tmp_path: Path, field: str, value: str) -> None:
    target = shared(tmp_path / "shared.yaml")
    data = read_config(target)
    projects = data["projects"]
    assert isinstance(projects, dict)
    projects["main"][field] = value
    write(target, data)
    cfg = personal(tmp_path / "personal.yaml", target)

    with pytest.raises(ConfigurationError) as caught:
        load_global_config(cfg)

    assert f"projects.main.{field}" in str(caught.value)
    assert "DO_NOT_LOG" not in str(caught.value)


@pytest.mark.parametrize("value", ["s3://bucket", "s3://bucket/prefix/", "prefix/sub"])
def test_shared_valid_s3_roots_still_load(tmp_path: Path, value: str) -> None:
    target = shared(tmp_path / "shared.yaml")
    data = read_config(target)
    projects = data["projects"]
    assert isinstance(projects, dict)
    projects["main"]["task_cache_s3"] = value
    write(target, data)

    assert load_global_config(personal(tmp_path / "personal.yaml", target)).projects["main"].task_cache_s3 == value


@pytest.mark.parametrize("value", ["s3://", "s3:///DO_NOT_LOG", "/", "   "])
def test_personal_malformed_task_cache_s3_is_rejected_at_load(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        CacheConfig.model_validate({"projects": {"alpha": {"task_cache_s3": value}}})

    issues = caught.value.errors(include_input=False, include_url=False)
    assert [issue["loc"] for issue in issues] == [("projects", "alpha", "task_cache_s3")]
    assert "DO_NOT_LOG" not in str(issues)


def test_personal_blank_task_cache_s3_still_means_unset() -> None:
    assert CacheProjectSettings(task_cache_s3="").task_cache_s3 is None


# ---------------------------------------------------------------------------
# Concurrent shared-policy writers
# ---------------------------------------------------------------------------


def _two_writers(tmp_path: Path) -> tuple[Path, Path]:
    """Two personal files attached to one shared file whose projects A and B carry policy."""
    alice = write_split_config_yaml(
        tmp_path / "alice.yaml",
        project_ids={"A": 1, "B": 2},
        sync_roots={"A": "s3://bucket/1", "B": "s3://bucket/2"},
        cache={"projects": {name: {"task_cache_s3": f"s3://cache/{name}"} for name in ("A", "B")}},
    )
    bob = personal(tmp_path / "bob.yaml", alice.with_name("alice-projects.yaml"))
    return alice, bob


def _edit(kind: str, config: SyncRootsConfig | IgnoreConfig | CacheConfig, project: str, value: int) -> None:
    if isinstance(config, IgnoreConfig):
        config.add_task(project, value, f"task-{value}")
    elif isinstance(config, SyncRootsConfig):
        config.projects[project] = f"s3://bucket/{value}"
    else:
        current = config.projects.get(project) or CacheProjectSettings()
        config.projects[project] = current.model_copy(update={kind: f"s3://cache/{value}"})


def _policy(config: ProjectConfig, kind: str, key: str) -> object:
    value = getattr(config.projects[key], kind)
    return [entry["id"] for entry in value] if kind == "ignore" else value


_SECTIONS: dict[str, type[SyncRootsConfig | IgnoreConfig | CacheConfig]] = {
    "ignore": IgnoreConfig,
    "sync_root": SyncRootsConfig,
    "task_cache_s3": CacheConfig,
}
_WRITTEN: dict[str, Callable[[int], object]] = {
    "ignore": lambda value: [value],
    "sync_root": "s3://bucket/{}".format,
    "task_cache_s3": "s3://cache/{}".format,
}


@pytest.mark.parametrize("kind", list(_SECTIONS))
def test_interleaved_policy_saves_keep_both_writers_changes(tmp_path: Path, kind: str) -> None:
    alice, bob = _two_writers(tmp_path)
    section = _SECTIONS[kind]
    alice_config = section.load(alice)
    bob_config = section.load(bob)
    _edit(kind, bob_config, "B", 200)
    bob_config.save(bob)
    _edit(kind, alice_config, "A", 100)
    alice_config.save(alice)

    shared = load_global_config(alice)
    assert _policy(shared, kind, "A") == _WRITTEN[kind](100)
    assert _policy(shared, kind, "B") == _WRITTEN[kind](200)


@pytest.mark.parametrize("kind", ["sync_root", "task_cache_s3"])
def test_conflicting_policy_save_is_refused_and_keeps_the_first_value(tmp_path: Path, kind: str) -> None:
    alice, bob = _two_writers(tmp_path)
    section = _SECTIONS[kind]
    alice_config = section.load(alice)
    bob_config = section.load(bob)
    _edit(kind, bob_config, "A", 200)
    bob_config.save(bob)
    _edit(kind, alice_config, "A", 100)
    shared_file = alice.with_name("alice-projects.yaml")
    before = shared_file.read_bytes()

    with pytest.raises(SharedConfigConflictError) as caught:
        alice_config.save(alice)

    assert str(shared_file.resolve()) in str(caught.value)
    assert "s3://" not in str(caught.value)
    assert shared_file.read_bytes() == before


@pytest.mark.parametrize("kind", list(_SECTIONS))
@pytest.mark.parametrize("aliased", [False, True])
def test_overlapping_policy_saves_refuse_contention_then_preserve_both_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, *, aliased: bool
) -> None:
    alice, bob = _two_writers(tmp_path)
    if aliased:
        alias = tmp_path / "team-alias.yaml"
        alias.symlink_to(alice.with_name("alice-projects.yaml"))
        personal(bob, alias)
    alice_config = _SECTIONS[kind].load(alice)
    bob_config = _SECTIONS[kind].load(bob)
    _edit(kind, alice_config, "A", 100)
    _edit(kind, bob_config, "B", 200)
    original_write = project_config._private_write
    shared_file = alice.with_name("alice-projects.yaml")
    overlapping = False

    def overlap_before_replace(path: Path, content: bytes, *, preserve_permissions: bool = False) -> None:
        nonlocal overlapping
        if path == shared_file and not overlapping:
            overlapping = True
            with pytest.raises(SharedConfigConflictError):
                bob_config.save(bob)
        original_write(path, content, preserve_permissions=preserve_permissions)

    monkeypatch.setattr(project_config, "_private_write", overlap_before_replace)
    alice_config.save(alice)
    bob_config.save(bob)

    shared_config = load_global_config(alice)
    assert _policy(shared_config, kind, "A") == _WRITTEN[kind](100)
    assert _policy(shared_config, kind, "B") == _WRITTEN[kind](200)


def test_failed_policy_save_releases_the_hold_and_keeps_the_lock_inode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, _bob = _two_writers(tmp_path)
    config = SyncRootsConfig.load(alice)
    config.projects["A"] = "s3://bucket/100"

    def fail_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("simulated save failure")

    with monkeypatch.context() as patched:
        patched.setattr(project_config, "_private_write", fail_write)
        with pytest.raises(OSError, match="simulated save failure"):
            config.save(alice)

    shared_path = alice.with_name("alice-projects.yaml")
    lock_path = shared_path.with_name(f".{shared_path.name}.lock")
    inode = lock_path.stat().st_ino
    config.save(alice)

    assert lock_path.stat().st_ino == inode
    assert load_global_config(alice).projects["A"].sync_root == "s3://bucket/100"


def _hold_shared_policy_save(personal: Path, ready: ProcessConnection) -> None:
    """Pause a real writer immediately before its atomic replacement."""
    config = SyncRootsConfig.load(personal)
    config.projects["A"] = "s3://bucket/100"
    original_write = project_config._private_write

    def pause_before_replace(path: Path, content: bytes, *, preserve_permissions: bool = False) -> None:
        ready.send("locked")
        ready.recv()
        original_write(path, content, preserve_permissions=preserve_permissions)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(project_config, "_private_write", pause_before_replace)
        config.save(personal)


def test_terminated_policy_writer_releases_its_lock(tmp_path: Path) -> None:
    alice, bob = _two_writers(tmp_path)
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_hold_shared_policy_save, args=(alice, child))
    process.start()
    child.close()
    try:
        assert parent.poll(10), "Writer did not reach the replacement boundary"
        assert parent.recv() == "locked"
        config = SyncRootsConfig.load(bob)
        config.projects["B"] = "s3://bucket/200"
        with pytest.raises(SharedConfigConflictError):
            config.save(bob)
    finally:
        process.terminate()
        process.join(timeout=5)
        if process.is_alive():
            process.kill()
            process.join(timeout=5)
        parent.close()
        process.close()

    config.save(bob)
    shared_config = load_global_config(bob)
    assert shared_config.projects["A"].sync_root == "s3://bucket/1"
    assert shared_config.projects["B"].sync_root == "s3://bucket/200"


def test_policy_lock_preserves_shared_access_under_restrictive_umask(tmp_path: Path) -> None:
    alice, _bob = _two_writers(tmp_path)
    shared_path = alice.with_name("alice-projects.yaml")
    shared_path.chmod(0o664)
    config = SyncRootsConfig.load(alice)
    config.projects["A"] = "s3://bucket/100"
    previous_umask = os.umask(0o077)
    try:
        config.save(alice)
    finally:
        os.umask(previous_umask)

    lock_path = shared_path.with_name(f".{shared_path.name}.lock")
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o664
    assert lock_path.stat().st_gid == shared_path.stat().st_gid
    assert stat.S_IMODE(shared_path.stat().st_mode) == 0o664


def test_policy_save_refuses_a_symlinked_lock_without_touching_its_target(tmp_path: Path) -> None:
    alice, _bob = _two_writers(tmp_path)
    shared_path = alice.with_name("alice-projects.yaml")
    original = shared_path.read_bytes()
    victim = tmp_path / "private.txt"
    victim.write_bytes(b"untouched")
    lock_path = shared_path.with_name(f".{shared_path.name}.lock")
    lock_path.symlink_to(victim)
    config = SyncRootsConfig.load(alice)
    config.projects["A"] = "s3://bucket/100"

    with pytest.raises(ConfigurationError, match="lock"):
        config.save(alice)

    assert victim.read_bytes() == b"untouched"
    assert lock_path.is_symlink()
    assert shared_path.read_bytes() == original


# Team writes use the raw global file as their baseline
# ---------------------------------------------------------------------------


def test_team_write_adds_no_new_keys_to_an_untouched_file(tmp_path: Path) -> None:
    target = shared(tmp_path / "shared.yaml")
    cfg = personal(tmp_path / "personal.yaml", target)

    ignore = IgnoreConfig.load(cfg)
    ignore.add_task("main", 9, "t9")
    ignore.save(cfg)

    document = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert {"schema_version", "cvat", "projects"} >= set(document)
    assert all("publication" not in project for project in document["projects"].values())
