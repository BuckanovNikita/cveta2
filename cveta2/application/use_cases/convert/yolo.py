"""YOLO conversion orchestration with explicit filesystem effects."""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import pandas as pd
from loguru import logger

from cveta2.application.ports.conversion import ConversionFiles
from cveta2.application.use_cases.convert.common import _BoxAdjustments, _SizeCache, prepare_export
from cveta2.domain.conversion import (
    UnreadableLabelError,
    _label_path_for_image,
    _make_csv_row_base,
    _normalize_class_names,
    _parse_label_text,
    _require_positive_dimensions,
    _yolo_fields_to_row,
    yolo_dataset_text,
    yolo_label_text,
)
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.output import preview_names


def _write_box_labels(  # noqa: PLR0913, PLR0917
    box_df: pd.DataFrame,
    output_dir: Path,
    label_map: dict[str, int],
    found: dict[str, Path],
    link_mode: str,
    images_processed: set[str],
    files: ConversionFiles,
) -> _BoxAdjustments:
    """Write YOLO label files and place images for box annotations."""
    adjustments = _BoxAdjustments()
    if box_df.empty:
        return adjustments
    for (raw_name, raw_split), group in box_df.groupby(["image_name", "split"]):
        name_s, split_s = str(raw_name), str(raw_split)

        if name_s not in images_processed:
            dst = output_dir / "images" / split_s / name_s
            files.materialize_image(found[name_s], dst, link_mode)
            images_processed.add(name_s)

        label_path = output_dir / "labels" / split_s / f"{Path(name_s).stem}.txt"
        labels = yolo_label_text(group, label_map, name_s)
        files.write_output_text(label_path, labels.text)
        adjustments.record(name_s, clipped=labels.clipped, dropped=labels.dropped)
    return adjustments


def _write_none_labels(  # noqa: PLR0913
    none_df: pd.DataFrame,
    output_dir: Path,
    found: dict[str, Path],
    link_mode: str,
    images_processed: set[str],
    *,
    box_images: set[tuple[str, str]],
    files: ConversionFiles,
) -> None:
    """Write empty label files and place images for none-shape rows."""
    if none_df.empty:
        return
    for _, row in none_df.iterrows():
        image_name = str(row["image_name"])
        split = str(row["split"])

        if image_name not in images_processed:
            dst = output_dir / "images" / split / image_name
            files.materialize_image(found[image_name], dst, link_mode)
            images_processed.add(image_name)

        label_path = output_dir / "labels" / split / f"{Path(image_name).stem}.txt"
        if (image_name, split) not in box_images:
            files.write_output_text(label_path, "")


def _write_dataset_yaml(
    output_dir: Path,
    splits: list[str],
    label_map: dict[str, int],
    files: ConversionFiles,
) -> None:
    """Write ultralytics dataset.yaml."""
    files.write_output_text(
        output_dir / "dataset.yaml",
        yolo_dataset_text(files.resolved_output_dir(output_dir), splits, label_map),
    )


def convert_to_yolo(  # noqa: PLR0913
    dataset: str | Path,
    output_dir: str | Path,
    *,
    image_dirs: Sequence[str | Path] | None = None,
    files: ConversionFiles,
    link_mode: Literal["auto", "reflink", "hardlink", "symlink", "copy"] = "auto",
    cache_images_roots: Sequence[Path] = (),
    use_image_paths: bool = False,
    cache_folder_roots: Sequence[Path] = (),
) -> Path:
    """Convert cveta2 dataset.csv to YOLO detection format.

    Returns the output directory path.
    """
    ctx = prepare_export(
        dataset,
        output_dir,
        image_dirs=image_dirs,
        link_mode=link_mode,
        label_start=0,
        files=files,
        cache_images_roots=cache_images_roots,
        use_image_paths=use_image_paths,
        cache_folder_roots=cache_folder_roots,
    )

    files.validate_yolo_output(ctx)
    files.prepare_yolo_output(ctx.output_dir, ctx.splits)

    box_df = ctx.df[ctx.df["instance_shape"] == "box"].copy()
    none_df = ctx.df[ctx.df["instance_shape"] == "none"].copy()

    images_processed: set[str] = set()
    adjustments = _write_box_labels(
        box_df,
        ctx.output_dir,
        ctx.label_map,
        ctx.found,
        ctx.link_mode,
        images_processed,
        files=files,
    )
    _write_none_labels(
        none_df,
        ctx.output_dir,
        ctx.found,
        ctx.link_mode,
        images_processed,
        files=files,
        box_images=set(box_df[["image_name", "split"]].itertuples(index=False, name=None)),
    )
    files.prune_yolo_output(ctx)
    _write_dataset_yaml(ctx.output_dir, ctx.splits, ctx.label_map, files)

    adjustments.warn()
    logger.info(
        f"Готово: {len(images_processed)} изображений, {len(box_df) - adjustments.dropped} боксов, "
        f"{len(ctx.label_map)} классов -> {ctx.output_dir}"
    )
    return ctx.output_dir


def _parse_label_file(path: Path, *, files: ConversionFiles) -> list[list[float]]:
    text = files.label_text(path)
    return [] if text is None else _parse_label_text(text, path)


def _labels_or_skip(path: Path, unreadable: list[Path], *, files: ConversionFiles) -> list[list[float]] | None:
    """Parse *path*, or warn, record it in *unreadable* and return ``None``."""
    try:
        return _parse_label_file(path, files=files)
    except UnreadableLabelError as exc:
        logger.warning(f"Пропуск: {exc}")
        unreadable.append(path)
        return None


def _warn_unreadable_labels(unreadable: list[Path]) -> None:
    if unreadable:
        logger.warning(
            f"Пропущено нечитаемых файлов разметки: {len(unreadable)} "
            f"({preview_names([str(path) for path in unreadable])})"
        )


def _dataset_images(
    ds_config: dict[object, object], dataset_root: Path, *, files: ConversionFiles
) -> list[tuple[str, Path]]:
    """List ``(split, image)`` for every declared split, in split then declaration order.

    Raises ``Cveta2Error`` when a listed image is absent from disk, before any
    label or image is read.
    """
    images: list[tuple[str, Path]] = []
    for split_key in ("train", "val", "test"):
        split_val = ds_config.get(split_key)
        if split_val:
            images.extend((split_key, path) for path in files.split_images(split_val, dataset_root))
    missing = [str(path) for _, path in images if not files.image_available(path)]
    if missing:
        raise Cveta2Error(
            f"Ошибка: не найдено {len(missing)} изображений из списка: {preview_names(missing)}. CSV не записан."
        )
    return images


def _from_yolo_dataset(
    yaml_path: Path,
    output_path: Path,
    *,
    read_all_sizes: bool,
    files: ConversionFiles,
) -> None:
    """Convert YOLO dataset (with dataset.yaml) to CSV."""
    ds_config = files.load_yaml(yaml_path)
    if not isinstance(ds_config, dict):
        raise Cveta2Error(f"Ошибка: {yaml_path} не содержит YAML-словарь")

    class_names = _normalize_class_names(ds_config.get("names", {}), yaml_path)
    if not class_names:
        raise Cveta2Error(f"Ошибка: в {yaml_path} не найдены имена классов (names)")

    sizes = _SizeCache(files=files, read_all=read_all_sizes)
    dataset_root = files.resolve_dataset_root(yaml_path, ds_config.get("path"))

    rows: list[dict[str, object]] = []
    frame_id = 0
    annotation_id = 1
    unreadable: list[Path] = []

    for split_key, img_path in _dataset_images(ds_config, dataset_root, files=files):
        labels = _labels_or_skip(_label_path_for_image(img_path), unreadable, files=files)
        if labels is None:
            continue
        img_w, img_h = sizes.get(img_path)
        _require_positive_dimensions(img_w, img_h, img_path.name)

        if not labels:
            rows.append(
                _make_csv_row_base(
                    "none",
                    img_path.name,
                    (img_w, img_h),
                    split=split_key,
                    frame_id=frame_id,
                )
            )
        else:
            for fields in labels:
                rows.append(
                    _yolo_fields_to_row(
                        fields,
                        class_names,
                        img_path,
                        img_w,
                        img_h,
                        split_key,
                        frame_id,
                        annotation_id,
                    )
                )
                annotation_id += 1

        frame_id += 1

    _warn_unreadable_labels(unreadable)
    files.write_conversion_csv(rows, output_path)


def _prediction_images(
    input_dir: Path,
    search_dirs: list[Path],
    unreadable: list[Path],
    *,
    files: ConversionFiles,
    folder_roots: Sequence[Path],
) -> list[tuple[list[list[float]], Path]]:
    """Pair the boxes of every non-empty prediction file with its image, in file order.

    Inside *folder_roots*, the configured shared cache folders, an image a
    symlink leads to is not taken. Raises ``Cveta2Error`` when a prediction
    file has no image, before any image is read.
    """
    label_files = files.prediction_labels(input_dir)
    if not label_files:
        raise Cveta2Error(f"Ошибка: не найдено .txt файлов в {input_dir}")

    predictions: list[tuple[list[list[float]], Path]] = []
    missing: list[str] = []
    for label_path in label_files:
        labels = _labels_or_skip(label_path, unreadable, files=files)
        if not labels:
            continue
        img_path = files.find_image_by_stem(
            label_path.stem, [input_dir, *search_dirs], subdirs=["images"], folder_roots=folder_roots
        )
        if img_path is None:
            missing.append(label_path.stem)
        else:
            predictions.append((labels, img_path))
    if missing:
        raise Cveta2Error(
            f"Ошибка: не найдены изображения для {len(missing)} файлов: {preview_names(missing)}. CSV не записан."
        )
    return predictions


def _from_yolo_predictions(  # noqa: PLR0913
    input_dir: Path,
    output_path: Path,
    names_file: Path | None,
    *,
    image_dirs: Sequence[str | Path] | None,
    read_all_sizes: bool,
    files: ConversionFiles,
    folder_roots: Sequence[Path],
) -> None:
    """Convert bare YOLO prediction .txt files to CSV."""
    class_names = files.load_class_names(names_file) if names_file else {}
    search_dirs = [Path(directory) for directory in image_dirs or ()]
    unreadable: list[Path] = []
    predictions = _prediction_images(input_dir, search_dirs, unreadable, files=files, folder_roots=folder_roots)

    sizes = _SizeCache(files=files, read_all=read_all_sizes)

    rows: list[dict[str, object]] = []
    annotation_id = 1
    for frame_id, (labels, img_path) in enumerate(predictions):
        img_w, img_h = sizes.get(img_path)
        _require_positive_dimensions(img_w, img_h, img_path.name)
        for fields in labels:
            rows.append(
                _yolo_fields_to_row(
                    fields,
                    class_names,
                    img_path,
                    img_w,
                    img_h,
                    None,
                    frame_id,
                    annotation_id,
                )
            )
            annotation_id += 1

    _warn_unreadable_labels(unreadable)

    files.write_conversion_csv(rows, output_path)


def convert_from_yolo(  # noqa: PLR0913
    input_dir: str | Path,
    output_csv: str | Path,
    *,
    files: ConversionFiles,
    names_file: str | Path | None = None,
    read_all_sizes: bool = True,
    image_dirs: Sequence[str | Path] | None = None,
    cache_folder_roots: Sequence[Path] = (),
) -> Path:
    """Convert YOLO detection format to cveta2 CSV.

    *cache_folder_roots* are the configured shared cache folders: prediction
    mode takes no image inside them that a symlink below the root leads to.
    Returns the output CSV path.
    """
    in_dir = Path(input_dir)
    output_path = Path(output_csv)
    names_path = Path(names_file) if names_file else None

    yaml_path = in_dir / "dataset.yaml"
    if files.dataset_yaml_available(yaml_path):
        logger.info(f"Режим датасета: найден {yaml_path}")
        _from_yolo_dataset(
            yaml_path,
            output_path,
            read_all_sizes=read_all_sizes,
            files=files,
        )
    else:
        logger.info("Режим предсказаний: dataset.yaml не найден")
        _from_yolo_predictions(
            in_dir,
            output_path,
            names_path,
            image_dirs=image_dirs,
            read_all_sizes=read_all_sizes,
            files=files,
            folder_roots=cache_folder_roots,
        )
    return output_path
