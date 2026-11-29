"""Where the caches of a command live: the shared cache folders of the selected global file.

The global file may list shared cache folders (``cache_folders``). When it
does, every command uses them and the cache paths of the personal file are
ignored; this module also finds those personal paths so the user can be told
once. Without the key nothing here changes what a command does.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from loguru import logger

from cveta2.adapters.config.project import optional_global_config, personal_config_path, read_config
from cveta2.domain.cache_folders import project_images_relpath


@dataclass(frozen=True)
class CacheLocations:
    """The cache locations one command resolved from its configuration.

    ``folders`` keeps the configured spelling and list order and is empty
    when no shared cache folder is configured. ``organization`` is the global
    file's ``cvat.organization``, ``""`` for the personal workspace or
    without a global file. ``ignored_personal_paths`` names the personal
    cache settings the folders replace, as (fixed key name, count).
    """

    folders: tuple[Path, ...]
    organization: str
    ignored_personal_paths: tuple[tuple[str, int], ...]

    @property
    def configured(self) -> bool:
        """Tell whether the global file lists at least one shared cache folder."""
        return bool(self.folders)

    def project_image_dirs(
        self, project_name: str, project_id: int, organization: str | None = None
    ) -> tuple[Path, ...]:
        """Return the project's image directory in every folder, in list order.

        *organization* ``None`` means the global file's organization; ``""``
        is the personal workspace.
        """
        relative = project_images_relpath(
            self.organization if organization is None else organization, project_name, project_id
        )
        return tuple(folder.joinpath(*relative.parts) for folder in self.folders)


def _filled(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _section(value: object) -> Mapping[object, object]:
    return value if isinstance(value, Mapping) else {}


def personal_cache_paths(raw: Mapping[object, object]) -> tuple[tuple[str, int], ...]:
    """Name the cache paths a personal file holds, as (fixed key name, count), never a value.

    Only a non-empty string counts as a path; a section of another shape
    holds none.
    """
    cache = _section(raw.get("cache"))
    per_project = [_section(fields) for fields in _section(cache.get("projects")).values()]
    counts = (
        ("cache.images_root", int(_filled(cache.get("images_root")))),
        ("cache.tasks_root", int(_filled(cache.get("tasks_root")))),
        ("cache.projects.*.images_root", sum(_filled(fields.get("images_root")) for fields in per_project)),
        ("cache.projects.*.tasks_root", sum(_filled(fields.get("tasks_root")) for fields in per_project)),
        ("image_cache", sum(map(_filled, _section(raw.get("image_cache")).values()))),
    )
    return tuple((name, count) for name, count in counts if count)


def _paths_in_file(personal: Path) -> tuple[tuple[str, int], ...]:
    return personal_cache_paths(cast("Mapping[object, object]", read_config(personal, missing_ok=True)))


def resolve_cache_locations(personal_path: Path | None = None, global_path: Path | None = None) -> CacheLocations:
    """Resolve the cache locations from the global file selected as every command selects it.

    The explicit *global_path* wins, then ``CVETA2_GLOBAL_CONFIG``, then the
    personal key ``global_config``. A configuration that cannot be loaded
    raises the loader's own error.
    """
    personal = personal_config_path(personal_path)
    config = optional_global_config(personal, global_path)
    if config is None:
        return CacheLocations((), "", ())
    folders = tuple(Path(value) for value in config.cache_folders)
    ignored = _paths_in_file(personal) if folders else ()
    return CacheLocations(folders, config.cvat.organization or "", ignored)


def leftover_personal_cache_paths(personal_path: Path, global_path: Path | None) -> tuple[tuple[str, int], ...]:
    """Return the personal cache paths the shared cache folders make unused.

    The global file is loaded only when the personal file holds a cache
    path, so an ordinary run reads one file.
    """
    if not _paths_in_file(personal_path):
        return ()
    return resolve_cache_locations(personal_path, global_path).ignored_personal_paths


def warn_ignored_personal_paths(paths: Sequence[tuple[str, int]]) -> None:
    """Warn once that the named personal cache paths are not used; the values are never printed."""
    if not paths:
        return
    keys = ", ".join(name if count == 1 else f"{name} ({count})" for name, count in paths)
    logger.warning(
        "Личные пути кэша не используются, потому что общая конфигурация задаёт "
        f"общие каталоги кэша (cache_folders): {keys}."
    )
