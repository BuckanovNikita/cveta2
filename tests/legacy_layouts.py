"""Personal configurations as released cveta2 versions wrote them, as raw YAML; test input only."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

# Every value a diagnostic must never echo; none can be a substring of a tmp_path.
SENTINELS = (
    "SENTINEL_PASSWORD",
    "SENTINEL_LOGIN",
    "SENTINEL_ORG",
    "SENTINEL_PROJECT",
    "sentinel-host.invalid",
    "/sentinel-root",
    "sentinel-team",
)
TEAM_FILE: Final = "sentinel-team.yaml"
TEAM = """\
schema_version: 1
cvat:
  host: https://team-cvat.example
  organization: team
projects:
  main:
    id: 12
"""


@dataclass(frozen=True)
class Layout:
    """A personal file's text and, when it references one, the global file's text."""

    personal: str
    team: str | None = None


def write_layout(directory: Path, layout: Layout) -> Path:
    """Write ``config.yaml`` (and the team file, when set) into *directory*; return the personal path."""
    personal = directory / "config.yaml"
    personal.write_text(layout.personal, encoding="utf-8")
    if layout.team is not None:
        (directory / TEAM_FILE).write_text(layout.team, encoding="utf-8")
    return personal


def write_team(directory: Path) -> Path:
    """Write the module's ``TEAM`` text as ``TEAM_FILE`` into *directory* and return its path."""
    path = directory / TEAM_FILE
    path.write_text(TEAM, encoding="utf-8")
    return path


_V010 = """\
cvat:
  host: https://sentinel-host.invalid
  organization: SENTINEL_ORG
  username: SENTINEL_LOGIN
  password: SENTINEL_PASSWORD
image_cache:
  SENTINEL_PROJECT: /sentinel-root/images/main
sync_roots:
  SENTINEL_PROJECT: s3://bucket/sentinel-root
ignore:
  SENTINEL_PROJECT: [101, '102']
cache:
  images_root: /sentinel-root/images
  tasks_root: /sentinel-root/tasks
  projects:
    SENTINEL_PROJECT:
      images_root: /sentinel-root/override
      ignored_prefix: images/
      task_cache_s3: s3://bucket/cache
upload:
  images_per_job: 100
  image_quality: 0
clearml:
  enabled: true
  projects:
    SENTINEL_PROJECT: {clearml_project: SENTINEL_PROJECT, clearml_dataset: SENTINEL_PROJECT}
"""
_NETWORK = """\
network:
  s3_workers: 8
  cvat_workers: 2
  retry_attempts: 5
  retry_max_wait: 30.0
"""
_V020 = (
    _V010.replace("  password: SENTINEL_PASSWORD\n", "  password: SENTINEL_PASSWORD\n  request_timeout: 300\n").replace(
        "image_quality: 0", "image_quality: 90"
    )
    + _NETWORK
)
_V0110 = _V020[: _V020.index("clearml:")] + _NETWORK

_ATTACHED_V013 = """\
schema_version: 1
project_config: sentinel-team.yaml
cvat:
  username: SENTINEL_LOGIN
  password: SENTINEL_PASSWORD
  request_timeout: 300
image_cache:
  SENTINEL_PROJECT: /sentinel-root/images/main
cache:
  images_root: /sentinel-root/images
  tasks_root: /sentinel-root/tasks
  projects:
    SENTINEL_PROJECT:
      images_root: /sentinel-root/override
network: {s3_workers: 16, cvat_workers: 4, retry_attempts: 5, retry_max_wait: 30.0}
upload: {images_per_job: 100, image_quality: 100}
"""
_UNVERSIONED_PROJECT_CONFIG = """\
project_config: sentinel-team.yaml
cvat:
  username: SENTINEL_LOGIN
  password: SENTINEL_PASSWORD
"""
_DUPLICATE_CVAT = """\
cvat:
  host: https://sentinel-host.invalid
  username: SENTINEL_LOGIN
cvat:
  host: https://sentinel-host.invalid
  username: SENTINEL_LOGIN
  password: SENTINEL_PASSWORD
"""
_INT_KEY_IMAGE_CACHE = """\
image_cache:
  2024: /sentinel-root/x
"""
# The `ignore` section is the marker; the keys alone would not make the file old.
_INT_KEY_DUPLICATE_CVAT = _DUPLICATE_CVAT + _INT_KEY_IMAGE_CACHE + "ignore:\n  SENTINEL_PROJECT: [101]\n"

OLD_LAYOUTS: dict[str, Layout] = {
    "v0.1.0": Layout(_V010),
    "v0.2.0": Layout(_V020),
    "v0.11.0": Layout(_V0110),
    "v0.13.0-attached": Layout(_ATTACHED_V013, TEAM),
    "unversioned-project-config": Layout(_UNVERSIONED_PROJECT_CONFIG, TEAM),
    "v0.11-int-key-duplicate-cvat": Layout(_INT_KEY_DUPLICATE_CVAT),
}

_ATTACHED_V016 = """\
schema_version: 1
global_config: sentinel-team.yaml
cvat: {username: SENTINEL_LOGIN, password: SENTINEL_PASSWORD}
cache: {images_root: /sentinel-root/images}
"""
_STANDALONE = """\
cvat:
  host: https://sentinel-host.invalid
  organization: SENTINEL_ORG
  username: SENTINEL_LOGIN
  password: SENTINEL_PASSWORD
cache: {images_root: /sentinel-root/images, tasks_root: /sentinel-root/tasks}
network: {s3_workers: 8}
upload: {images_per_job: 50}
"""

CURRENT_LAYOUTS: dict[str, Layout] = {
    # The global file's `projects.main.name` draws today's warning.
    "v0.16-attached": Layout(_ATTACHED_V016, TEAM.replace("    id: 12\n", "    id: 12\n    name: Main\n")),
    "v0.17-attached": Layout(_ATTACHED_V016, TEAM),
    "standalone-connection-only": Layout(_STANDALONE),
    "v0.15.1-empty-host": Layout("cvat: {host: '', username: SENTINEL_LOGIN, password: SENTINEL_PASSWORD}\n", TEAM),
    "v0.17-unknown-key": Layout(_ATTACHED_V016 + "extras: 1\n", TEAM),
    "schema-2-project-config": Layout(
        "schema_version: 2\nproject_config: sentinel-team.yaml\ncvat: {username: SENTINEL_LOGIN}\n", TEAM
    ),
    "versioned-duplicate-key": Layout(
        "schema_version: 1\nglobal_config: sentinel-team.yaml\ncvat: {username: a}\ncvat: {username: a}\n", TEAM
    ),
    # Unversioned standalone files whose only problem is a key the strict reader refuses: no marker.
    "unversioned-duplicate-cvat": Layout(_DUPLICATE_CVAT),
    "unversioned-int-key-image-cache": Layout(
        "cvat: {host: https://sentinel-host.invalid, username: SENTINEL_LOGIN, password: SENTINEL_PASSWORD}\n"
        + _INT_KEY_IMAGE_CACHE
    ),
    # An unversioned global file with projects: `_mixed_policy` is true, only its shape keeps it from migration.
    "global-as-personal": Layout(TEAM.replace("schema_version: 1\n", "")),
    # Hand-written global files that do not validate today: only their shape keeps them from migration.
    "global-as-personal-misspelled-key": Layout(TEAM.replace("schema_version: 1\n", "") + "local_overides: true\n"),
    "global-as-personal-splits": Layout(
        TEAM.replace("schema_version: 1\n", "") + "datasets:\n  ds:\n    splits: {train: 0.8}\n"
    ),
}
# The layouts above that are global configurations given as the personal file.
GLOBAL_AS_PERSONAL: Final = ("global-as-personal", "global-as-personal-misspelled-key", "global-as-personal-splits")
# The layouts above whose only problem is a duplicated or non-string key, with the position the strict reader names.
ODD_KEYS_ONLY: Final = {
    "unversioned-duplicate-cvat": "line 4, column 1",
    "unversioned-int-key-image-cache": "line 3, column 3",
}
