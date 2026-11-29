"""Conversion preparation and dimension caching over supplied ports."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from loguru import logger

from cveta2.application.ports.conversion import ConversionFiles
from cveta2.domain.conversion import (
    ExportContext,
    _validate_export_rows,
    _validate_splits,
)
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.output import preview_names


@dataclass
class _BoxAdjustments:
    """Clipped and dropped box counts of one export, with the affected image names."""

    clipped: int = 0
    dropped: int = 0
    clipped_images: list[str] = field(default_factory=list)
    dropped_images: list[str] = field(default_factory=list)

    def record(self, image_name: str, *, clipped: int, dropped: int) -> None:
        """Add one image's counts."""
        self.clipped += clipped
        self.dropped += dropped
        if clipped:
            self.clipped_images.append(image_name)
        if dropped:
            self.dropped_images.append(image_name)

    def warn(self) -> None:
        """Summarize clipped and dropped boxes, each in one warning line."""
        if self.clipped:
            logger.warning(
                f"Боксы, выходящие за границы изображения, обрезаны по ним: {self.clipped} "
                f"({preview_names(self.clipped_images)})"
            )
        if self.dropped:
            logger.warning(
                f"Пропущены боксы меньше 1 px по ширине или высоте после обрезки: {self.dropped} "
                f"({preview_names(self.dropped_images)})"
            )


class _SizeCache:
    """Cache image dimensions, optionally reading only the first image.

    When *read_all* is False, reads the first image to determine
    the size and reuses it for all subsequent images.  When *read_all* is
    True, every image is opened individually.
    """

    def __init__(self, *, files: ConversionFiles, read_all: bool) -> None:
        self._files = files
        self._read_all = read_all
        self._cached: tuple[int, int] | None = None

    def get(self, img_path: Path) -> tuple[int, int]:
        """Return ``(width, height)`` for *img_path*."""
        if self._read_all:
            return self._files.image_size(img_path)
        if self._cached is None:
            self._cached = self._files.image_size(img_path)
            logger.debug(f"Размер изображений (по первому файлу): {self._cached[0]}x{self._cached[1]}")
        return self._cached


def _existing_image_paths(
    df: pd.DataFrame, files: ConversionFiles, *, exclude: Path, folder_roots: Sequence[Path]
) -> dict[str, Path]:
    """Return, per image name, the ``image_path`` of its first row that names an existing file outside *exclude*.

    A path inside one of *folder_roots* that a symlink below the root leads to is not taken.
    """
    if "image_path" not in df:
        return {}
    found: dict[str, Path] = {}
    absent: set[str] = set()
    for name, value in zip(df["image_name"], df["image_path"], strict=True):
        if name in found or not isinstance(value, str) or value in absent or not Path(value).is_absolute():
            continue
        if files.image_available(Path(value), exclude=exclude, folder_roots=folder_roots):
            found[name] = Path(value)
        else:
            absent.add(value)
    return found


def prepare_export(  # noqa: PLR0913
    dataset: str | Path,
    output_dir: str | Path,
    *,
    image_dirs: Sequence[str | Path] | None,
    files: ConversionFiles,
    link_mode: str,
    label_start: int,
    cache_images_roots: Sequence[Path] = (),
    use_image_paths: bool = False,
    cache_folder_roots: Sequence[Path] = (),
) -> ExportContext:
    """Load CSV, validate splits, build label map, and resolve images.

    *label_start* controls the first class ID (0 for YOLO, 1 for COCO).
    *use_image_paths* is set when shared cache folders are configured, also
    when none of them is available: an image is then first taken from a
    row's existing ``image_path``. The rest is searched in *image_dirs*, then
    in *cache_images_roots*, the ``images/`` subtrees of the readable
    folders, where a name found in more than one project counts as missing.
    *cache_folder_roots* are all configured shared cache folders: inside
    them no step takes a file that a symlink below the folder root leads to.
    A file inside *output_dir* is never taken, by ``image_path`` or by search.
    Raises ``Cveta2Error`` when an image is found in no search directory, so
    an export never starts with an image it cannot place.
    """
    csv_path = Path(dataset)
    out_dir = Path(output_dir)

    df = files.read_dataset_csv(csv_path, {"image_name", "instance_shape", "split"})
    df = df[df["instance_shape"].isin(["box", "none"])].copy()
    _validate_splits(df)
    _validate_export_rows(df, csv_path)
    if link_mode not in {"auto", "reflink", "hardlink", "symlink", "copy"}:
        raise Cveta2Error(f"Неизвестный link-mode: {link_mode!r}")

    box_df = df[df["instance_shape"] == "box"]
    label_map: dict[str, int] = {}
    if not box_df.empty:
        unique_labels = sorted(box_df["instance_label"].dropna().unique())
        label_map = {name: idx + label_start for idx, name in enumerate(unique_labels)}
    logger.info(f"Классов: {len(label_map)}, map: {label_map}")

    search_dirs = [Path(directory) for directory in image_dirs or ()]
    # The previous output must never serve as its own image source.
    found = (
        _existing_image_paths(df, files, exclude=out_dir, folder_roots=cache_folder_roots) if use_image_paths else {}
    )
    located, missing = files.resolve_images(
        set(df["image_name"].unique()) - found.keys(), search_dirs, exclude=out_dir, folder_roots=cache_folder_roots
    )
    found.update(located)
    if cache_images_roots and missing:
        located, missing, ambiguous = files.resolve_images_in_cache_folders(
            missing, cache_images_roots, exclude=out_dir
        )
        found.update(located)
        if ambiguous:
            logger.warning(
                f"Имена изображений найдены в нескольких каталогах проектов общих каталогов кэша ({ambiguous}) — "
                "такие изображения считаются ненайденными; укажите --image-dir."
            )
    if missing:
        raise Cveta2Error(
            f"Ошибка: не найдено {len(missing)} изображений: {preview_names(missing)}. Выгрузка не начата."
        )

    splits = sorted(df["split"].unique())
    logger.info(f"Сплиты: {splits}")

    return ExportContext(df, out_dir, link_mode, label_map, found, splits)
