"""Russian CLI presentation for the CSV check, bundle preparation and bundle publication."""

import argparse
import shlex
import sys
from pathlib import Path

from loguru import logger
from pydantic import ValidationError

from cveta2.composition.configuration import prompts_available
from cveta2.domain.bundle.models import ClassChange, MissingImageFilesError, UploadCancelled
from cveta2.domain.bundle.preparation import MissingDecisions, PreparedDataset, PrepareOptions
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.verification.models import ValidationOptions, ValidationResult
from cveta2.interfaces.commands.interactive.bundle import collect_decisions
from cveta2.interfaces.commands.verification_report import VerificationReport, verification_report
from cveta2.interfaces.datasets import prepare_dataset, upload_dataset, verify
from cveta2.interfaces.diagnostics import validation_diagnostic


def configure_verify(parser: argparse.ArgumentParser) -> None:
    """Declare the CSV check and the bundle preparation of a full fetch directory."""
    parser.add_argument(
        "input",
        help="CSV-файл для проверки или каталог полной выгрузки для подготовки набора.",
    )
    csv_check = parser.add_argument_group("проверка CSV")
    csv_check.add_argument(
        "--profile",
        choices=("cveta2", "clearml-yolo"),
        default="cveta2",
        help="Профиль проверки CSV.",
    )
    csv_check.add_argument(
        "--check-images",
        action="store_true",
        help="Декодировать локальные изображения.",
    )
    csv_check.add_argument("--image-root", type=Path, help="Каталог для пустых image_path.")
    csv_check.add_argument(
        "--iou-threshold",
        type=float,
        default=0.99,
        help="Порог поиска дубликатов (0, 1].",
    )
    cleanup = parser.add_mutually_exclusive_group()
    cleanup.add_argument(
        "--clean",
        action="store_true",
        help="Разрешить исправления и удаление отклонённых строк (для CSV требует --output-dir; "
        "при подготовке включено по умолчанию).",
    )
    cleanup.add_argument(
        "--no-clean",
        action="store_true",
        help="Подготовка: не убирать отклонённые строки; если они есть, набор не готовится.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Новый каталог отчёта CSV или подготовленного набора (по умолчанию <каталог>-prepared).",
    )
    preparation = parser.add_argument_group("подготовка каталога")
    preparation.add_argument("--clearml-project", help="Проект ClearML.")
    preparation.add_argument("--dataset-name", help="Имя набора ClearML.")
    preparation.add_argument("--output-uri", help="Куда ClearML загружает файлы набора.")
    preparation.add_argument("--api-url", help="Публичный HTTP(S) API классов.")
    preparation.add_argument(
        "--local-root",
        action="append",
        default=[],
        help="Разрешённый локальный каталог; можно повторять.",
    )
    preparation.add_argument(
        "--s3-root",
        action="append",
        default=[],
        help="Разрешённый s3://bucket/prefix; можно повторять.",
    )
    preparation.add_argument(
        "--empty-class",
        type=int,
        action="append",
        default=[],
        help="Номер API класса для исключения; можно повторять.",
    )
    preparation.add_argument(
        "--include-class",
        type=int,
        action="append",
        default=[],
        help="Номер класса, исключённого в родителе, который надо вернуть; можно повторять.",
    )
    preparation.add_argument(
        "--non-interactive",
        action="store_true",
        help="Не запрашивать недостающие решения.",
    )
    # What "not given" looks like for each preparation flag, as this parser defines it.
    parser.set_defaults(preparation_defaults={name: parser.get_default(name) for name in _PREPARATION_FLAGS})


def configure_upload_dataset(parser: argparse.ArgumentParser) -> None:
    """Accept a prepared directory and the one override of the split rule."""
    parser.add_argument(
        "prepared_dir",
        type=Path,
        help="Каталог, подготовленный cveta2 verify.",
    )
    parser.add_argument(
        "--force-resplit",
        action="store_true",
        help="Разрешить другой split у изображений, уже опубликованных в родителе.",
    )


def _totals(result: ValidationResult) -> str:
    return f"{result.input_row_count} строк; допустимых {len(result.clean)}, отклонённых {len(result.broken)}."


# Destinations of the flags that only a full fetch directory takes.
_PREPARATION_FLAGS = (
    "clearml_project",
    "dataset_name",
    "output_uri",
    "api_url",
    "local_root",
    "s3_root",
    "empty_class",
    "include_class",
    "no_clean",
)


def _prepare_options(args: argparse.Namespace) -> PrepareOptions:
    if args.check_images or args.image_root is not None or args.iou_threshold != ValidationOptions().iou_threshold:
        raise Cveta2Error(
            "Параметры --check-images, --image-root и изменённый --iou-threshold "
            "относятся к проверке CSV; подготовка каталога всегда проверяет изображения."
        )
    if both := sorted(set(args.empty_class) & set(args.include_class)):
        raise Cveta2Error(f"Класс {both[0]} указан и в --empty-class, и в --include-class.")
    return PrepareOptions(
        project=args.clearml_project,
        dataset_name=args.dataset_name,
        output_uri=args.output_uri,
        api_url=args.api_url,
        local_roots=tuple(args.local_root),
        s3_roots=tuple(args.s3_root),
        class_empty={**dict.fromkeys(args.empty_class, True), **dict.fromkeys(args.include_class, False)},
        clean=not args.no_clean,
    )


def _class_change(change: ClassChange) -> str:
    if change.kind == "renamed":
        return f"Класс переименован: {change.prod_id} {change.old_name} → {change.name}"
    return f"Класс добавлен: {change.prod_id} {change.name}"


def _broken_images(result: PreparedDataset) -> str | None:
    """Name ``broken-images.csv`` and what it holds, so dropped rows are noticed even on success."""
    broken = result.validation.broken_images
    if broken.empty:
        return None
    path = result.directory / "broken-images.csv"
    if "image_name" not in broken:
        return f"В broken-images.csv записано {len(broken)} строк: {path}"
    images = broken["image_name"].nunique()
    return f"В broken-images.csv записано {len(broken)} строк {images} изображений с отклонёнными строками: {path}"


def _report_preparation(result: PreparedDataset, report: VerificationReport, *, clean: bool) -> None:
    report.validation(result.validation.result, cleanup_refused=not clean, by_image=True)
    for blocker in result.blockers:
        report.finding(blocker, blocker, blocker=True)
    for change in result.changes:
        report.finding("Классы", _class_change(change), affected=(change.prod_id,), unit="классов")
    for mark in result.mark_changes:
        report.finding(
            "Исключения классов",
            f"Класс {mark.prod_id} {mark.name} {'исключён' if mark.empty else 'возвращён'}",
            affected=(mark.prod_id,),
            unit="классов",
        )
    for root in result.dropped_local_roots:
        report.finding("Корни родителя", f"Корень родителя {root} не найден на этой машине и не перенесён")
    for item in result.pending:
        report.finding("Перед публикацией", item)
    broken_rows = result.validation.broken_images
    if "image_name" in broken_rows:
        report.record(f"Строки затронутых изображений: {broken_rows['image_name'].tolist()!r}")
    verdict = "Набор подготовлен" if result.ready else "Набор не подготовлен"
    report.show(f"{verdict}: {_totals(result.validation.result)}")
    if result.split_prefilled:
        _show_detail(report, f"split заполнен из родителя у {result.split_prefilled} изображений")
    if broken := _broken_images(result):
        _show_detail(report, broken)
    _show_detail(report, f"Отчёт: {result.directory / 'report.json'}")
    if not result.ready:
        raise SystemExit(1)
    _show_detail(report, f"Набор подготовлен: {result.directory}")
    _show_detail(report, f"Затем: cveta2 upload-dataset {shlex.quote(str(result.directory))}")


def _show_detail(report: VerificationReport, detail: str) -> None:
    report.record(detail)
    sys.stdout.write(detail + "\n")


def _prepare(args: argparse.Namespace, report: VerificationReport) -> None:
    options = _prepare_options(args)
    while True:
        try:
            result = prepare_dataset(args.input, output_dir=args.output_dir, options=options)
            break
        except MissingDecisions as error:
            if args.non_interactive or not prompts_available():
                raise
            report.record(str(error))
            options = collect_decisions(options, error.decisions)
    _report_preparation(result, report, clean=options.clean)


def _validate_csv_arguments(args: argparse.Namespace) -> None:
    # A mistyped directory is not a directory either: name the missing path before judging the flags.
    if not Path(args.input).exists():
        raise Cveta2Error(f"Нет такого файла или каталога: {args.input}")
    # A flag counts once given, even with an empty value.
    if any(getattr(args, name) != default for name, default in args.preparation_defaults.items()):
        raise Cveta2Error("Настройки подготовки относятся к каталогу полной выгрузки.")
    if args.clean and args.output_dir is None:
        raise Cveta2Error("Для --clean требуется --output-dir.")


def run_verify(args: argparse.Namespace) -> None:
    """Prepare a bundle from a directory, else check a CSV; findings exit one, operational errors two."""
    try:
        with verification_report(args.input, "verify") as report:
            directory = Path(args.input).is_dir()
            report.record("Подготовка каталога" if directory else f"Проверка CSV · {args.profile}")
            try:
                _verify(args, report, directory=directory)
            except MissingImageFilesError as error:
                report.finding(
                    "Нет файлов изображений",
                    error.paths[0],
                    blocker=True,
                    affected=error.paths,
                    unit="файлов",
                )
                report.show("Подготовка прервана.")
                raise
    except (KeyboardInterrupt, UploadCancelled):
        logger.info("Проверка отменена.")
        raise SystemExit(1) from None
    except (Cveta2Error, ValidationError, OSError) as error:
        detail = validation_diagnostic(error) if isinstance(error, ValidationError) else str(error)
        logger.info(f"Ошибка проверки: {detail}")
        raise SystemExit(2) from error


def _verify(args: argparse.Namespace, report: VerificationReport, *, directory: bool) -> None:
    if directory:
        _prepare(args, report)
        return
    _validate_csv_arguments(args)
    result = verify(
        args.input,
        profile=args.profile,
        options=ValidationOptions(
            check_images=args.check_images,
            image_root=args.image_root,
            iou_threshold=args.iou_threshold,
            emit_warnings=False,
        ),
        output_dir=args.output_dir,
        clean=args.clean,
    )
    cleanup_refused = result.requires_cleanup and not args.clean
    blocked = result.structural_errors or cleanup_refused
    report.validation(result, cleanup_refused=cleanup_refused)
    verdict = "CSV не прошёл проверку" if blocked else "CSV прошёл проверку"
    report.show(f"{verdict}: {_totals(result)}")
    if args.output_dir is not None:
        names = ("report.json", "broken.csv", "clean.csv") if args.clean else ("report.json", "broken.csv")
        for name in names:
            _show_detail(report, f"Артефакт: {args.output_dir / name}")
    if blocked:
        raise SystemExit(1)


def run_upload_dataset(args: argparse.Namespace) -> None:
    """Report success only after the adapter proves remote finalization."""
    try:
        result = upload_dataset(args.prepared_dir, force_resplit=args.force_resplit)
        logger.info(f"Опубликован датасет {result.dataset_id}, версия {result.version or 'назначена сервером'}.")
    except KeyboardInterrupt:
        logger.info("Публикация отменена.")
        raise SystemExit(1) from None
    except UploadCancelled as error:
        logger.info(f"Публикация отменена: {error}")
        raise SystemExit(1) from error
    except (Cveta2Error, ValidationError, OSError) as error:
        logger.info(f"Ошибка публикации: {error}")
        raise SystemExit(2) from error
