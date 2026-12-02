"""Shared cache locations from the selected global configuration."""

from dataclasses import dataclass
from pathlib import Path

from cveta2.adapters.config.project import optional_global_config
from cveta2.domain.cache_folders import project_images_relpath


@dataclass(frozen=True)
class CacheLocations:
    """The cache locations one command resolved from its configuration.

    ``folders`` keeps the configured spelling and list order and is empty
    when no shared cache folder is configured. ``organization`` is the global
    file's ``cvat.organization``, ``""`` for the personal workspace or
    without a global file.
    """

    folders: tuple[Path, ...]
    organization: str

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


def resolve_cache_locations(personal_path: Path | None = None, global_path: Path | None = None) -> CacheLocations:
    """Resolve the cache locations from the global file selected as every command selects it.

    The explicit *global_path* wins, then ``CVETA2_GLOBAL_CONFIG``, then the
    personal key ``global_config``. A configuration that cannot be loaded
    raises the loader's own error.
    """
    config = optional_global_config(personal_path, global_path)
    if config is None:
        return CacheLocations((), "")
    folders = tuple(Path(value) for value in config.cache_folders)
    return CacheLocations(folders, config.cvat.organization or "")
