"""Production conversion/merge composition preserving workflow signatures."""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import pandas as pd
from loguru import logger

from cveta2.adapters.config.cache_locations import resolve_cache_locations
from cveta2.adapters.config.project import project_config_path
from cveta2.adapters.config.settings import ImageCacheConfig, get_config_path
from cveta2.adapters.files.conversion import LocalConversionFiles
from cveta2.adapters.files.dataset import LocalDatasetFiles
from cveta2.adapters.files.image_search import cache_project_dirs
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


def _conversion_sources(image_dir_args: Sequence[str | Path] | None) -> tuple[list[Path], list[Path], bool]:
    """Return where one conversion looks for images.

    The result is the search directories, the ``images/`` subtrees of the
    readable shared cache folders, and whether shared cache folders are
    configured (also when none of them is available). With shared cache
    folders the personal ``image_cache`` directories are not searched. The
    folders are opened once, so each unavailable folder is reported once.
    """
    explicit = [Path(directory) for directory in image_dir_args or ()]
    # A fault of the personal file (an old layout, a global file given as personal) is raised here, as before.
    if project_config_path(get_config_path()) is None:
        return _build_search_dirs(image_dir_args), [], False
    try:
        locations = resolve_cache_locations()
    except Cveta2Error as error:
        logger.warning(
            f"Общая конфигурация не читается ({type(error).__name__}) — изображения ищутся только в --image-dir."
        )
        return explicit, [], False
    if not locations.configured:
        return _build_search_dirs(image_dir_args), [], False
    folders = open_cache_folders(locations=locations)
    if folders is None:
        return explicit, [], True
    return explicit, [root / IMAGES_SUBDIR for root in folders.readable()], True


def convert_to_yolo(
    dataset: str | Path,
    output_dir: str | Path,
    *,
    image_dirs: Sequence[str | Path] | None = None,
    link_mode: Literal["auto", "reflink", "hardlink", "symlink", "copy"] = "auto",
) -> Path:
    """Compose production dependencies and export YOLO."""
    search_dirs, cache_images_roots, use_image_paths = _conversion_sources(image_dirs)
    return export_yolo(
        dataset,
        output_dir,
        image_dirs=search_dirs,
        link_mode=link_mode,
        files=LocalConversionFiles(),
        cache_images_roots=cache_images_roots,
        use_image_paths=use_image_paths,
    )


def convert_to_coco(
    dataset: str | Path,
    output_dir: str | Path,
    *,
    image_dirs: Sequence[str | Path] | None = None,
    link_mode: Literal["auto", "reflink", "hardlink", "symlink", "copy"] = "auto",
) -> Path:
    """Compose production dependencies and export COCO."""
    search_dirs, cache_images_roots, use_image_paths = _conversion_sources(image_dirs)
    return export_coco(
        dataset,
        output_dir,
        image_dirs=search_dirs,
        link_mode=link_mode,
        files=LocalConversionFiles(),
        cache_images_roots=cache_images_roots,
        use_image_paths=use_image_paths,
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
    if files.dataset_yaml_available(Path(input_dir) / "dataset.yaml"):
        search_dirs = list(image_dirs or ())
    else:
        search, roots, _use_image_paths = _conversion_sources(image_dirs)
        # Prediction mode looks a stem up in each directory itself, never below it, and the
        # folders keep images two levels down, so their project directories are listed too.
        projects = [directory for root in roots for _key, directory in cache_project_dirs(root)]
        search_dirs = [*search, *roots, *projects]
    return import_yolo(
        input_dir,
        output_csv,
        names_file=names_file,
        read_all_sizes=read_all_sizes,
        image_dirs=search_dirs,
        files=files,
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
