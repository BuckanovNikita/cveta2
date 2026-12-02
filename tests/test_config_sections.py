"""Tests for config sections: image_cache, sync_roots, and preset priority."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from cveta2.adapters.config.project import load_global_config
from cveta2.adapters.config.settings import (
    CacheConfig,
    CvatConfig,
    ImageCacheConfig,
    NetworkConfig,
    SectionConfig,
    SyncRootsConfig,
    UploadConfig,
    _parse_int_env,
)
from cveta2.domain.configuration.models import ConfigurationError, MigrationRequired
from tests.helpers import write_config_yaml, write_split_config_yaml


def _attach_shared_fixture(path: Path, names: tuple[str, ...] = ()) -> None:
    """Rewrite a one-file fixture as a current personal file attached to a global file beside it."""
    data = yaml.safe_load(path.read_bytes()) or {}
    cvat = data.setdefault("cvat", {})
    cvat.setdefault("host", "http://localhost:8080")
    projects = (
        set(names)
        | set(data.get("sync_roots", {}))
        | set(data.get("ignore", {}))
        | set(data.get("image_cache", {}))
        | set(data.get("cache", {}).get("projects", {}))
    )
    project_ids = {name: index for index, name in enumerate(sorted(projects), start=1)}
    write_split_config_yaml(path, project_ids=project_ids, **data)


def test_load_config_without_image_cache(tmp_path: Path) -> None:
    cfg_path = write_split_config_yaml(tmp_path / "config.yaml", project_ids={}, cvat={"host": "http://localhost:8080"})
    ic = ImageCacheConfig.load(cfg_path)
    assert ic.projects == {}


def test_image_cache_missing_file(tmp_path: Path) -> None:
    ic = ImageCacheConfig.load(tmp_path / "nonexistent.yaml")
    assert ic.projects == {}


def test_get_cache_dir_known_project() -> None:
    ic = ImageCacheConfig(projects={"coco8-dev": Path("/mnt/data/coco8")})
    assert ic.get_cache_dir("coco8-dev") == Path("/mnt/data/coco8")


def test_get_cache_dir_unknown_project() -> None:
    ic = ImageCacheConfig(projects={"coco8-dev": Path("/mnt/data/coco8")})
    assert ic.get_cache_dir("unknown") is None


def test_set_cache_dir_adds_project() -> None:
    ic = ImageCacheConfig()
    ic.set_cache_dir("new-proj", Path("/data/new"))
    assert ic.get_cache_dir("new-proj") == Path("/data/new")


def test_set_cache_dir_overwrites_existing() -> None:
    ic = ImageCacheConfig(projects={"proj": Path("/old")})
    ic.set_cache_dir("proj", Path("/new"))
    assert ic.get_cache_dir("proj") == Path("/new")


def test_load_config_with_sync_roots(tmp_path: Path) -> None:
    cfg_path = write_config_yaml(
        tmp_path / "config.yaml",
        cvat={"host": "http://localhost:8080"},
        sync_roots={
            "coco8-dev": "s3://bucket/images/my_favourite",
            "other-project": "bare/prefix",
        },
    )
    _attach_shared_fixture(cfg_path)
    cfg = SyncRootsConfig.load(cfg_path)
    assert cfg.get_root("coco8-dev") == "s3://bucket/images/my_favourite"
    assert cfg.get_root("other-project") == "bare/prefix"


def test_load_config_without_sync_roots(tmp_path: Path) -> None:
    cfg_path = write_split_config_yaml(tmp_path / "config.yaml", project_ids={}, cvat={"host": "http://localhost:8080"})
    cfg = SyncRootsConfig.load(cfg_path)
    assert cfg.projects == {}


def test_sync_roots_missing_file(tmp_path: Path) -> None:
    cfg = SyncRootsConfig.load(tmp_path / "nonexistent.yaml")
    assert cfg.projects == {}


def test_load_config_invalid_section(tmp_path: Path) -> None:
    cfg_path = write_config_yaml(tmp_path / "config.yaml", sync_roots=["not", "a", "dict"])
    with pytest.raises(MigrationRequired):
        SyncRootsConfig.load(cfg_path)


def test_empty_project_entries_mean_not_configured(tmp_path: Path) -> None:
    """A cleared value (``coco8-dev:`` or ``''``) must not become a real path.

    ``str(None)`` is the literal ``"None"`` — images would land in ``./None/``
    and a sync root of ``"None"`` lists nothing — and ``Path("")`` is the
    working directory.  ``CacheConfig`` already reads the same input as
    "unset"; the per-project sections must agree with it.
    """
    cfg_path = write_config_yaml(
        tmp_path / "config.yaml",
        image_cache={"a": None, "b": "", "c": "/x"},
        sync_roots={"a": None, "c": "pre"},
    )

    _attach_shared_fixture(cfg_path)
    assert ImageCacheConfig.load(cfg_path).projects == {}
    assert SyncRootsConfig.load(cfg_path).projects == {"c": "pre"}


def test_save_load_round_trip_preserves_other_sections(tmp_path: Path) -> None:
    cfg_path = write_config_yaml(
        tmp_path / "config.yaml",
        cvat={"host": "http://localhost:8080"},
        image_cache={"proj-a": "/data/a"},
    )

    _attach_shared_fixture(cfg_path)
    SyncRootsConfig(projects={"proj-a": "s3://custom/images"}).save(cfg_path)

    reloaded = SyncRootsConfig.load(cfg_path)
    assert reloaded.projects == {"proj-a": "s3://custom/images"}

    with cfg_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert CvatConfig.load(cfg_path).host == "http://localhost:8080"
    assert "image_cache" not in data
    assert "sync_roots" not in data
    assert load_global_config(cfg_path).projects["proj-a"].sync_root == "s3://custom/images"


def test_save_empty_config_removes_section(tmp_path: Path) -> None:
    cfg_path = write_config_yaml(tmp_path / "config.yaml", sync_roots={"proj": "old/root"})

    _attach_shared_fixture(cfg_path)
    SyncRootsConfig().save(cfg_path)

    with cfg_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert "sync_roots" not in data


def test_get_root_unknown_project() -> None:
    cfg = SyncRootsConfig(projects={"known": "some/root"})
    assert cfg.get_root("unknown") is None


_CVAT_ENV_VARS = (
    "CVAT_HOST",
    "CVAT_ORGANIZATION",
    "CVAT_USERNAME",
    "CVAT_PASSWORD",
)


def _clear_cvat_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CVAT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def test_default_config_path_is_not_the_real_home() -> None:
    """The import-time CONFIG_PATH must point inside the throwaway test home.

    ``CvatConfig.save`` and ``CvatConfig.from_file`` take ``path=CONFIG_PATH`` as
    a default argument, bound when the module is imported — no fixture can
    redirect it afterwards. If ``tests/env_isolation.py`` stops being loaded
    (``-p tests.env_isolation`` in addopts), those defaults silently point at the
    developer's real ``~/.config/cveta2/`` and a stray no-path call overwrites it.
    """
    from cveta2.adapters.config.settings import CONFIG_DIR, CONFIG_PATH

    assert "cveta2-test-home-" in str(CONFIG_DIR)
    assert CONFIG_PATH == CONFIG_DIR / "config.yaml"


def test_no_team_file_leaves_cvat_host_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no user config file and no env vars, preset values are used."""
    _clear_cvat_env(monkeypatch)

    cfg_path = tmp_path / "nonexistent.yaml"
    cfg = CvatConfig.load(config_path=cfg_path)

    assert cfg.host == ""


def test_user_config_overrides_preset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """User config file values override the preset."""
    _clear_cvat_env(monkeypatch)

    cfg_path = write_split_config_yaml(
        tmp_path / "config.yaml", project_ids={}, cvat={"host": "https://custom-cvat.example.com"}
    )

    cfg = CvatConfig.load(config_path=cfg_path)
    assert cfg.host == "https://custom-cvat.example.com"


def test_retired_host_does_not_override_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retired host input does not override the personal file."""
    monkeypatch.setenv("CVAT_HOST", "https://env-cvat.example.com")
    for var in ("CVAT_ORGANIZATION", "CVAT_USERNAME", "CVAT_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    cfg_path = write_split_config_yaml(
        tmp_path / "config.yaml", project_ids={}, cvat={"host": "https://file-cvat.example.com"}
    )

    cfg = CvatConfig.load(config_path=cfg_path)
    assert cfg.host == "https://file-cvat.example.com"


def test_preset_does_not_override_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preset has no credentials; user-provided ones are preserved."""
    _clear_cvat_env(monkeypatch)

    cfg_path = write_split_config_yaml(
        tmp_path / "config.yaml",
        project_ids={},
        cvat={
            "host": "http://localhost:8080",
            "username": "admin",
            "password": "secret",
        },
    )

    cfg = CvatConfig.load(config_path=cfg_path)
    assert cfg.username == "admin"
    assert cfg.password == "secret"


# ---------------------------------------------------------------------------
# cache section
# ---------------------------------------------------------------------------


# env / merge precedence
# ---------------------------------------------------------------------------


def test_from_env_reads_credentials_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Credentials are read while retired identity variables are ignored."""
    monkeypatch.setenv("CVAT_HOST", "https://env.example")
    monkeypatch.setenv("CVAT_ORGANIZATION", "env-org")
    monkeypatch.setenv("CVAT_USERNAME", "env-user")
    monkeypatch.setenv("CVAT_PASSWORD", "env-pass")

    cfg = CvatConfig.from_env()

    assert cfg.host == ""
    assert cfg.organization is None
    assert cfg.username == "env-user"
    assert cfg.password == "env-pass"


@pytest.mark.parametrize(
    "field",
    ["host", "organization", "username", "password"],
    ids=["host", "organization", "username", "password"],
)
def test_merge_prefers_a_set_override_and_keeps_the_base_otherwise(
    field: str,
) -> None:
    """Each string field independently follows ``override or self``.

    ``request_timeout`` had its own precedence table; the four ``or`` fallbacks
    did not, so ``organization`` in particular could become ``and`` (yielding
    the base value even when the override was set) unnoticed.
    """
    base = CvatConfig.model_validate({field: "from-base"})
    override = CvatConfig.model_validate({field: "from-override"})

    assert base.merge(CvatConfig()).model_dump()[field] == "from-base"
    assert base.merge(override).model_dump()[field] == "from-override"


def test_load_prefers_an_explicit_path_over_the_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``CvatConfig.load(config_path=...)`` must not read ``CVETA2_CONFIG``.

    Every earlier test wrote its config to ``tmp_path/"config.yaml"``, which is
    exactly where the autouse fixture points ``CVETA2_CONFIG`` — so dropping
    the explicit argument made no observable difference.
    """
    _clear_cvat_env(monkeypatch)
    monkeypatch.setenv(
        "CVETA2_CONFIG",
        str(
            write_split_config_yaml(
                tmp_path / "env.yaml", project_ids={}, cvat={"host": "https://from-env-var.example"}
            )
        ),
    )
    explicit = write_split_config_yaml(
        tmp_path / "explicit.yaml", project_ids={}, cvat={"host": "https://from-argument.example"}
    )

    assert CvatConfig.load(config_path=explicit).host == "https://from-argument.example"


def test_section_load_and_save_prefer_an_explicit_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same argument-over-env rule for the generic section load/save."""
    env_path = write_config_yaml(tmp_path / "env.yaml", sync_roots={"p": "env/root"})
    _attach_shared_fixture(env_path)
    monkeypatch.setenv("CVETA2_CONFIG", str(env_path))
    explicit = write_config_yaml(tmp_path / "explicit.yaml", sync_roots={"p": "explicit/root"})

    _attach_shared_fixture(explicit)
    assert SyncRootsConfig.load(explicit).get_root("p") == "explicit/root"

    SyncRootsConfig(projects={"p": "written/root"}).save(explicit)

    assert SyncRootsConfig.load(explicit).get_root("p") == "written/root"
    assert SyncRootsConfig.load(env_path).get_root("p") == "env/root"


# ---------------------------------------------------------------------------
# writing the config file
# ---------------------------------------------------------------------------


# network section
# ---------------------------------------------------------------------------


def test_network_defaults_keep_cvat_below_s3() -> None:
    """CVAT rate-limits long before object storage does.

    Equal worker counts would spend the extra CVAT parallelism on 429
    backoff sleeps, which is slower than not fanning out at all.
    """
    network = NetworkConfig()

    assert network.cvat_workers < network.s3_workers
    assert network.retry_attempts > 1


def test_environment_overrides_network_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """These are the knobs to turn for one run on a rate-limited link."""
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setenv("CVETA2_S3_WORKERS", "4")
    monkeypatch.setenv("CVETA2_CVAT_WORKERS", "1")
    monkeypatch.setenv("CVETA2_RETRY_ATTEMPTS", "11")

    network = NetworkConfig.resolve(cfg_path)

    assert (network.s3_workers, network.cvat_workers) == (4, 1)
    assert network.retry_attempts == 11


@pytest.mark.parametrize("raw", ["abc", "0", "-3", ""], ids=list("abcd"))
def test_unusable_environment_values_fall_back_to_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    """A typo must not silently serialize every transfer or crash the run."""
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setenv("CVETA2_S3_WORKERS", raw)

    assert NetworkConfig.resolve(cfg_path).s3_workers == NetworkConfig().s3_workers


def test_a_single_retry_attempt_from_the_environment_is_reported_not_fatal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    """``=1`` is a natural spelling of "no retries", and the field rejects it.

    Letting it through to ``NetworkConfig`` raises a pydantic error no CLI
    layer catches; the env override promises to warn and ignore instead.
    """
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setenv("CVETA2_RETRY_ATTEMPTS", "1")

    assert NetworkConfig.resolve(cfg_path).retry_attempts == NetworkConfig().retry_attempts
    assert any("CVETA2_RETRY_ATTEMPTS" in message for message in capture_logs)


def test_the_lowest_usable_retry_count_from_the_environment_is_honoured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two attempts is the field's own floor, so the env bound must match it."""
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setenv("CVETA2_RETRY_ATTEMPTS", "2")

    assert NetworkConfig.resolve(cfg_path).retry_attempts == 2


@pytest.mark.parametrize("raw", ["0", "-3"], ids=["zero", "negative"])
def test_a_worker_count_below_one_is_reported_not_swallowed(
    monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], raw: str
) -> None:
    """Falling back silently would look like the setting had been applied.

    Zero is the case worth naming: the fallback also happens to be reached
    because ``0`` is falsy, so nothing downstream can tell an ignored value
    from an honoured one.
    """
    monkeypatch.setenv("CVETA2_S3_WORKERS", raw)

    assert _parse_int_env("CVETA2_S3_WORKERS") is None
    assert any("CVETA2_S3_WORKERS" in message for message in capture_logs)


def test_unusable_environment_values_are_named_but_not_echoed(tmp_path: Path) -> None:
    """The warning names the variable and never repeats what the shell held (ADR 0004)."""
    cfg_path = write_split_config_yaml(tmp_path / "config.yaml", project_ids={}, cvat={"host": "http://localhost:8080"})
    env = {name: value for name, value in os.environ.items() if not name.startswith(("CVETA2_", "CVAT_"))}
    env |= {
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / ".config"),
        "XDG_CACHE_HOME": str(tmp_path / ".cache"),
        "CVETA2_CONFIG": str(cfg_path),
        "CVETA2_S3_WORKERS": "DO-NOT-SHOW-7919",
        "CVETA2_RETRY_ATTEMPTS": "-7919",
    }
    result = subprocess.run(
        [sys.executable, "-c", "from cveta2.adapters.config.settings import NetworkConfig; NetworkConfig.resolve()"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "CVETA2_S3_WORKERS" in result.stderr
    assert "CVETA2_RETRY_ATTEMPTS" in result.stderr
    for output in (result.stdout, result.stderr):
        assert "DO-NOT-SHOW-7919" not in output
        assert "-7919" not in output


@pytest.mark.parametrize(
    "section",
    [{"s3_workers": 0}, {"cvat_workers": -1}, {"retry_attempts": 1}],
    ids=["no_s3_workers", "negative_cvat_workers", "retry_attempts_too_low"],
)
def test_worker_counts_that_cannot_work_are_rejected_at_load(section: dict[str, int]) -> None:
    """Zero workers is a hang and one attempt is no retry at all.

    Rejecting at load names the setting; accepting it produces a run that
    quietly does nothing the setting promised.
    """
    with pytest.raises(ValidationError):
        NetworkConfig.model_validate(section)


@pytest.mark.parametrize(
    "section",
    [
        ImageCacheConfig(projects={"p": Path("/x")}),
        CacheConfig(images_root=Path("/x")),
        NetworkConfig(s3_workers=8),
        UploadConfig(images_per_job=20),
    ],
)
def test_personal_settings_cannot_be_saved(tmp_path: Path, section: SectionConfig) -> None:
    path = write_split_config_yaml(tmp_path / "mine.yaml", project_ids={})
    original = path.read_bytes()
    with pytest.raises(ConfigurationError):
        section.save(path)
    assert path.read_bytes() == original
