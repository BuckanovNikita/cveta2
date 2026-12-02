"""Writers of the global configuration."""

import os
import stat
from pathlib import Path

import pytest
import yaml

from cveta2.adapters.config.project import (
    SharedConfigConflictError,
    find_project_key,
    load_global_config,
    read_config,
    read_global_file,
    write_shared_project_fields,
)
from cveta2.domain.configuration.models import (
    ConfigurationError,
    MigrationRequired,
    ProjectConfig,
    ProjectDefinition,
)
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
    other_project: dict[str, object] | None = None,
) -> Path:
    """Write a global file with one ``retail`` project, published only when *publication* is given."""
    retail: dict[str, object] = {"id": 123, "name": "Retail shelves", "sync_root": "s3://my-bucket/images"}
    if publication is not None:
        retail["publication"] = publication
    projects = {"retail": retail}
    if other_project is not None:
        projects["other"] = other_project
    data: dict[str, object] = {
        "schema_version": 1,
        "cvat": {"host": _HOST, "organization": _ORGANIZATION},
        "projects": projects,
    }
    if local_overrides is not None:
        data["local_overrides"] = local_overrides
    return write(path, data)


def personal(path: Path, reference: Path) -> Path:
    """Write a personal file with credentials for the selected global configuration."""
    return write(
        path,
        {
            "schema_version": 2,
            "global_config": str(reference),
            "cvat": {"username": "alice", "password": "private"},
        },
    )


def _setup(
    tmp_path: Path,
    *,
    local_overrides: bool | None = True,
    publication: dict[str, object] | None = None,
    other_project: dict[str, object] | None = None,
) -> tuple[Path, Path]:
    global_file = team(
        tmp_path / "team.yaml", local_overrides=local_overrides, publication=publication, other_project=other_project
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
    with pytest.raises(ConfigurationError, match="publication"):
        write_shared_project_fields(cfg, {"retail": {"publication.clearml.project": "Retail/Datasets"}})
    assert global_file.read_bytes() == before

    team(global_file, publication=_PUBLICATION)
    before = global_file.read_bytes()
    with pytest.raises(ConfigurationError, match="publication"):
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


def test_writer_cannot_enable_local_overrides(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path, local_overrides=None)
    before = global_file.read_bytes()

    with pytest.raises(ConfigurationError, match="local_overrides"):
        write_shared_project_fields(cfg, {}, settings={"local_overrides": True})

    assert global_file.read_bytes() == before


def test_writer_refuses_an_unknown_setting(tmp_path: Path) -> None:
    cfg, global_file = _setup(tmp_path)
    before = global_file.read_bytes()

    with pytest.raises(ConfigurationError, match=r"cvat\.username"):
        write_shared_project_fields(cfg, {}, settings={"cvat.username": "bob"})

    assert global_file.read_bytes() == before


def test_writer_adds_a_new_project_definition(tmp_path: Path) -> None:
    global_file = write(
        tmp_path / "team.yaml",
        {"schema_version": 1, "cvat": {"host": _HOST, "organization": _ORGANIZATION}, "projects": {}},
    )
    cfg = personal(tmp_path / "config.yaml", global_file)

    write_shared_project_fields(cfg, {}, new_projects={"retail": ProjectDefinition(id=123)})
    assert load_global_config(cfg).projects["retail"] == ProjectDefinition(id=123)

    before = global_file.read_bytes()
    with pytest.raises(ConfigurationError, match="123"):
        write_shared_project_fields(cfg, {}, new_projects={"other": ProjectDefinition(id=123)})
    with pytest.raises(ConfigurationError, match="retail"):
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
    cfg = tmp_path / "config.yaml"

    write_shared_project_fields(cfg, {}, settings={"cvat.organization": "other-team"}, global_path=global_file)

    assert read_global_file(global_file).cvat.organization == "other-team"
    assert not cfg.exists()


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


def test_read_global_file_never_reads_the_personal_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    global_file = team(tmp_path / "team.yaml")
    (tmp_path / "old").mkdir()
    monkeypatch.setenv("CVETA2_CONFIG", str(write_layout(tmp_path / "old", OLD_LAYOUTS["v0.1.0"])))
    assert read_global_file(global_file).cvat.host == _HOST
    with pytest.raises(MigrationRequired):
        load_global_config(None, global_file)


def test_read_global_file_names_the_invalid_field(tmp_path: Path) -> None:
    global_file = write(tmp_path / "team.yaml", {"schema_version": 1, "cvat": {"host": "ftp://x"}})
    with pytest.raises(ConfigurationError) as caught:
        read_global_file(global_file)
    assert str(global_file) in str(caught.value)
    assert "fields: cvat.host" in str(caught.value)


def test_editing_a_global_file_preserves_other_projects_and_retired_keys(tmp_path: Path) -> None:
    archived = {"archived-entry": {"original-value": [1, 2]}}
    global_file = team(tmp_path / "team.yaml", publication=_PUBLICATION, other_project={"id": 5})
    original = {**read_config(global_file), "datasets": archived}
    write(global_file, original)
    cfg = personal(tmp_path / "config.yaml", global_file)

    before = read_global_file(global_file)
    write_shared_project_fields(cfg, {"other": {"ignored_prefix": "old/"}})
    assert read_global_file(global_file).projects["other"].ignored_prefix == "old/"
    assert read_global_file(global_file).projects["retail"] == before.projects["retail"]
    written = read_config(global_file)
    assert isinstance(original["projects"], dict)
    assert isinstance(written["projects"], dict)
    assert written["projects"]["retail"] == original["projects"]["retail"]
    assert written["datasets"] == archived
    assert written["local_overrides"] is True


def test_lock_of_a_read_only_global_file_stays_writable_for_its_owner(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o444)
    with pytest.raises(ConfigurationError, match="read-only"):
        write_shared_project_fields(
            tmp_path / "config.yaml", {"retail": {"ignored_prefix": "raw/"}}, global_path=global_file
        )
    lock = global_file.with_name(f".{global_file.name}.lock")
    assert stat.S_IMODE(lock.stat().st_mode) == 0o644


def test_writer_recovers_when_a_read_only_file_is_made_writable(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    global_file.chmod(0o444)
    with pytest.raises(ConfigurationError, match="read-only"):
        write_shared_project_fields(
            tmp_path / "config.yaml", {"retail": {"ignored_prefix": "raw/"}}, global_path=global_file
        )
    global_file.chmod(0o644)
    write_shared_project_fields(
        tmp_path / "config.yaml", {"retail": {"ignored_prefix": "raw/"}}, global_path=global_file
    )
    assert read_global_file(global_file).projects["retail"].ignored_prefix == "raw/"


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
def test_a_lock_that_cannot_be_opened_is_named_with_what_to_do(tmp_path: Path) -> None:
    global_file = team(tmp_path / "team.yaml")
    lock = global_file.with_name(f".{global_file.name}.lock")
    # The lock an older version left beside a read-only global file.
    lock.write_bytes(b"0")
    lock.chmod(0o444)
    before = global_file.read_bytes()
    with pytest.raises(ConfigurationError) as caught:
        write_shared_project_fields(
            tmp_path / "config.yaml", {"retail": {"ignored_prefix": "raw/"}}, global_path=global_file
        )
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
        with pytest.raises(ConfigurationError) as caught:
            write_shared_project_fields(
                tmp_path / "config.yaml", {"retail": {"ignored_prefix": "raw/"}}, global_path=global_file
            )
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
    global_file = team(
        tmp_path / "team.yaml", publication=publication, other_project={"id": 124, "publication": publication}
    )
    with pytest.raises(ConfigurationError) as caught:
        read_global_file(global_file)
    assert str(global_file) in str(caught.value)
    assert str(caught.value).endswith("ClearML destination pairs must be unique")
    assert "SENTINEL" not in str(caught.value)
