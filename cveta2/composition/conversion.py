"""Production conversion/merge composition preserving workflow signatures."""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal, NamedTuple

import pandas as pd
from loguru import logger

from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.config.project import project_config_path
from cveta2.adapters.config.settings import ImageCacheConfig, get_config_path
from cveta2.adapters.files.conversion import LocalConversionFiles
from cveta2.adapters.files.dataset import LocalDatasetFiles
from cveta2.adapters.files.image_search import cache_project_dirs, searchable_cache_dir
from cveta2.application.use_cases.convert.coco import convert_to_coco as export_coco
from cveta2.application.use_cases.convert.yolo import convert_from_yolo as import_yolo
from cveta2.application.use_cases.convert.yolo import convert_to_yolo as export_yolo
from cveta2.application.use_cases.merge import merge_datasets as merge
from cveta2.application.use_cases.whats_new import compute_baseline as baseline
from cveta2.composition.files import open_cache_folders
from cveta2.domain.baseline import WhatsNewBaseline
from cveta2.domain.cache_folders import IMAGES_SUBDIR
from cveta2.domain.errors import Cveta2Error


def _build_search_dirs(image_dir_args: Sequence[str | Path] | None) -> list[Path]:
    """Resolve command-provided directories and configured cache search values."""
    dirs = [Path(directory) for directory in image_dir_args or ()]
    for cache_dir in ImageCacheConfig.load().projects.values():
        if cache_dir not in dirs:
            dirs.append(cache_dir)
    return dirs


class _Sources(NamedTuple):
    """Where one conversion looks for images."""

    search_dirs: list[Path]
    """The ``--image-dir`` directories and, without shared cache folders, the personal ``image_cache`` ones."""
    images_roots: list[Path]
    """The ``images/`` subtrees of the readable shared cache folders."""
    use_image_paths: bool
    """Whether shared cache folders are configured, also when none of them is available."""
    folder_roots: list[Path]
    """Every configured shared cache folder, available or not: inside them no symlink is followed."""


def _sources(image_dir_args: Sequence[str | Path] | None) -> _Sources:
    """Return where one conversion looks for images.

    With shared cache folders the personal ``image_cache`` directories are
    not searched. The folders are opened once, so each unavailable folder is
    reported once.
    """
    explicit = [Path(directory) for directory in image_dir_args or ()]
    # A fault of the personal file (an old layout, a global file given as personal) is raised here, as before.
    if project_config_path(get_config_path()) is None:
        return _Sources(_build_search_dirs(image_dir_args), [], use_image_paths=False, folder_roots=[])
    try:
        locations = resolve_cache_locations()
    except Cveta2Error as error:
        logger.warning(
            f"Общая конфигурация не читается ({type(error).__name__}) — изображения ищутся только в --image-dir."
        )
        return _Sources(explicit, [], use_image_paths=False, folder_roots=[])
    if not locations.configured:
        return _Sources(_build_search_dirs(image_dir_args), [], use_image_paths=False, folder_roots=[])
    folders = open_cache_folders(locations=locations)
    if folders is None:
        return _Sources(explicit, [], use_image_paths=True, folder_roots=list(locations.folders))
    return _Sources(
        explicit,
        [root / IMAGES_SUBDIR for root in folders.readable()],
        use_image_paths=True,
        folder_roots=list(folders.roots),
    )


def _conversion_sources(image_dir_args: Sequence[str | Path] | None) -> tuple[list[Path], list[Path], bool]:
    """Return the search directories, the folders' ``images/`` subtrees and whether folders are configured."""
    sources = _sources(image_dir_args)
    return sources.search_dirs, sources.images_roots, sources.use_image_paths


def convert_to_yolo(
    dataset: str | Path,
    output_dir: str | Path,
    *,
    image_dirs: Sequence[str | Path] | None = None,
    link_mode: Literal["auto", "reflink", "hardlink", "symlink", "copy"] = "auto",
) -> Path:
    """Compose production dependencies and export YOLO."""
    sources = _sources(image_dirs)
    return export_yolo(
        dataset,
        output_dir,
        image_dirs=sources.search_dirs,
        link_mode=link_mode,
        files=LocalConversionFiles(),
        cache_images_roots=sources.images_roots,
        use_image_paths=sources.use_image_paths,
        cache_folder_roots=sources.folder_roots,
    )


def convert_to_coco(
    dataset: str | Path,
    output_dir: str | Path,
    *,
    image_dirs: Sequence[str | Path] | None = None,
    link_mode: Literal["auto", "reflink", "hardlink", "symlink", "copy"] = "auto",
) -> Path:
    """Compose production dependencies and export COCO."""
    sources = _sources(image_dirs)
    return export_coco(
        dataset,
        output_dir,
        image_dirs=sources.search_dirs,
        link_mode=link_mode,
        files=LocalConversionFiles(),
        cache_images_roots=sources.images_roots,
        use_image_paths=sources.use_image_paths,
        cache_folder_roots=sources.folder_roots,
    )


def convert_from_yolo(
    input_dir: str | Path,
    output_csv: str | Path,
    *,
    names_file: str | Path | None = None,
    read_all_sizes: bool = True,
    image_dirs: Sequence[str | Path] | None = None,
) -> Path:
    """Compose production dependencies and import YOLO."""
    files = LocalConversionFiles()
    search_dirs: Sequence[str | Path]
    folder_roots: list[Path] = []
    if files.dataset_yaml_available(Path(input_dir) / "dataset.yaml"):
        search_dirs = list(image_dirs or ())
    else:
        sources = _sources(image_dirs)
        folder_roots = sources.folder_roots
        # A directory this user cannot read is reported once here and left out: the lookup would stop on it.
        roots = [root for root in sources.images_roots if searchable_cache_dir(root)]
        # Prediction mode looks a stem up in each directory itself, never below it, and the
        # folders keep images two levels down, so their project directories are listed too.
        projects = [
            directory
            for root in roots
            for _key, directory in cache_project_dirs(root)
            if searchable_cache_dir(directory)
        ]
        search_dirs = [*sources.search_dirs, *roots, *projects]
    return import_yolo(
        input_dir,
        output_csv,
        names_file=names_file,
        read_all_sizes=read_all_sizes,
        image_dirs=search_dirs,
        files=files,
        cache_folder_roots=folder_roots,
    )


def merge_datasets(  # noqa: PLR0913 - mirrors the public merge options
    old: str | Path,
    new: str | Path,
    output: str | Path,
    *,
    deleted: str | Path | None = None,
    in_progress: str | Path | None = None,
    by_task: bool = False,
) -> pd.DataFrame:
    """Compose production dependencies and merge dataset CSVs."""
    return merge(old, new, output, deleted=deleted, in_progress=in_progress, by_task=by_task, files=LocalDatasetFiles())


def compute_baseline(df: pd.DataFrame, path: Path) -> WhatsNewBaseline:
    """Compose persistence for a dataset baseline."""
    return baseline(df, path, files=LocalDatasetFiles())
