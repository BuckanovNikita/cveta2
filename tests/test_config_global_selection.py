"""Selecting the global configuration with --global-config, CVETA2_GLOBAL_CONFIG and global_config."""

from pathlib import Path

import pytest
import yaml

from cveta2.adapters.config.project import project_config_path
from cveta2.domain.configuration.models import ConfigurationError


def _write(path: Path, data: dict[str, object]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _global(path: Path) -> Path:
    return _write(
        path,
        {
            "schema_version": 1,
            "cvat": {"host": "https://cvat.example", "organization": "team"},
            "projects": {"main": {"id": 7, "name": "Main project"}},
        },
    )


def _personal(path: Path, **keys: str) -> Path:
    return _write(path, {"schema_version": 2, "cvat": {"username": "alice", "password": "pass"}, **keys})


def test_new_spellings_select_the_global_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    flag = _global(tmp_path / "flag.yaml")
    env = _global(tmp_path / "env.yaml")
    key = _global(tmp_path / "team" / "key.yaml")
    cfg = tmp_path / "personal.yaml"

    assert project_config_path(cfg, flag) == flag.resolve()

    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(env))
    assert project_config_path(cfg) == env.resolve()
    monkeypatch.delenv("CVETA2_GLOBAL_CONFIG")

    _personal(cfg, global_config="team/key.yaml")
    assert project_config_path(cfg) == key.resolve()


def test_precedence_flag_then_env_then_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    flag = _global(tmp_path / "flag.yaml")
    env = _global(tmp_path / "env.yaml")
    key = _global(tmp_path / "key.yaml")
    cfg = _personal(tmp_path / "personal.yaml", global_config=str(key))
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(env))

    assert project_config_path(cfg, flag) == flag.resolve()
    assert project_config_path(cfg) == env.resolve()
    monkeypatch.delenv("CVETA2_GLOBAL_CONFIG")
    assert project_config_path(cfg) == key.resolve()


def test_a_versioned_personal_file_without_a_reference_names_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CVETA2_GLOBAL_CONFIG", raising=False)
    cfg = _personal(tmp_path / "personal.yaml")

    with pytest.raises(ConfigurationError) as caught:
        project_config_path(cfg)

    assert "cveta2 setup" in str(caught.value)
