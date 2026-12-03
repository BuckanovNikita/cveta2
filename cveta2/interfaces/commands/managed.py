"""Command-line presentation for managed datasets."""

import argparse
import shlex
import sys
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from cveta2.composition.managed import resolve_directory
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.publication import ManagedPublicationError
from cveta2.domain.managed.publication_validation import CLASS_BLOCKER_CODES, class_blockers
from cveta2.domain.output import preview_names
from cveta2.interfaces.commands.verification_report import VerificationReport, verification_report
from cveta2.interfaces.managed_dataset import ManagedDataset

if TYPE_CHECKING:
    from cveta2.domain.managed.publication import ManagedPublicationPreview


def configure_managed_get(parser: argparse.ArgumentParser) -> None:
    """Accept an exact project/name reference or one ClearML version ID."""
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("reference", nargs="?", help="Проект[/Подпроект...]/Имя набора ClearML.")
    selector.add_argument("--from-version", dest="version_id", help="Идентификатор версии ClearML.")
    parser.add_argument("--output", type=Path, help="Каталог копии (по умолчанию имя набора).")


def run_managed_get(args: argparse.Namespace) -> None:
    """Download a writable managed checkout without prompting."""
    dataset = ManagedDataset.get(args.reference, version_id=args.version_id, output=args.output)
    sys.stdout.write(
        f"Рабочая копия сохранена в {dataset.directory}.\ncveta2 dataset verify {shlex.quote(str(dataset.directory))}\n"
    )
    sys.stdout.flush()


def configure_managed_verify(parser: argparse.ArgumentParser) -> None:
    """Accept the directory holding the managed payload."""
    parser.add_argument("directory", type=Path, help="Каталог управляемого набора данных.")
    parser.add_argument("--for-publish", action="store_true", help="Проверить изображения и подготовить публикацию.")
    parser.add_argument("--output", type=Path, help="Отдельный каталог отчёта и предпросмотра публикации.")
    parser.add_argument("--force-resplit", action="store_true", help="Разрешить изменение опубликованных split.")


def _show_blocker(report: VerificationReport, blocker: str) -> None:
    path, separator, reason = blocker.partition(": ")
    _, archive, relative = path.rpartition("/extended/")
    if separator and path.startswith("/") and archive:
        name = "extended/" + relative
        cause = (
            reason.partition(" named ")[0] if reason.startswith("expected exactly one regular tar member") else reason
        )
        report.record(blocker)
        report.finding(cause, name, blocker=True, affected=(name,), unit="архивов")
    else:
        report.finding(blocker, blocker, blocker=True)


def _show_preview(
    result: "ManagedPublicationPreview", directory: Path, report: VerificationReport, *, force_resplit: bool
) -> None:
    changes = result.changes
    report.record(f"Изменения: {asdict(changes)!r}")
    shown: tuple[str, ...] = ()
    if result.validation is not None:
        # A class finding blocks publication by itself, so its row stands for the blocker that repeats it.
        report.validation(result.validation, by_image=True, blocking_codes=CLASS_BLOCKER_CODES)
        shown = class_blockers(result.validation)
    for blocker in result.blockers:
        if blocker in shown:
            report.record(blocker)
        elif blocker.startswith("Pending split for: ") and changes.missing_split_images:
            report.record(blocker)
            report.finding(
                "Pending split",
                f"Pending split for: {changes.missing_split_images[0]}",
                blocker=True,
                affected=changes.missing_split_images,
                unit="изображений",
            )
        elif blocker.startswith("Published splits changed.") and changes.split_changes:
            report.finding(
                "Published splits changed",
                blocker,
                blocker=True,
                affected=tuple(name for name, _, _ in changes.split_changes),
                unit="изображений",
            )
        else:
            _show_blocker(report, blocker)
    verdict = "Публикация возможна" if result.ready else "Публикация заблокирована"
    findings = len(result.validation.issues) if result.validation is not None else 0
    report.show(
        f"{verdict}. Замечаний — {findings}, блокирующих условий — {len(result.blockers)}, "
        f"автоисправлений — {result.autofixes}, карантин — {len(changes.quarantined_images)} изображений."
    )
    report.record(f"Артефакты: {result.report_path}, {result.errors_csv}, {result.preview_directory}")
    destination = result.destination
    if destination is not None:
        storage = destination.output_uri or "хранилище по умолчанию в ClearML"
        sys.stdout.write(f"ClearML {destination.project}/{destination.dataset} · {storage}\n")
    added = preview_names(changes.added_images) or "—"
    removed = preview_names(changes.removed_images) or "—"
    split = preview_names([f"{name} ({old} → {new})" for name, old, new in changes.split_changes]) or "—"
    sys.stdout.write(
        f"Добавлены изображения ({len(changes.added_images)}): {added}\n"
        f"Удалены изображения ({len(changes.removed_images)}): {removed}\n"
        f"Изменены split ({len(changes.split_changes)}): {split}\n"
        f"Автоисправлений — {result.autofixes}, изображений на проверку — {len(changes.quarantined_images)}.\n"
        f"Отчёт: {result.report_path}\n"
        f"CSV для проверки: {result.errors_csv}\n"
    )
    draft = shlex.quote(str(directory))
    force = " --force-resplit" if force_resplit else ""
    if result.ready:
        sys.stdout.write(f"Предпросмотр: {result.preview_directory}\ncveta2 dataset publish {draft}{force}\n")
    else:
        output = shlex.quote(str(result.report_path.parent))
        sys.stdout.write(f"cveta2 dataset verify {draft} --for-publish --output {output}{force}\n")
    sys.stdout.flush()


def run_managed_verify(args: argparse.Namespace) -> None:
    """Inspect local or publication evidence and report the findings."""
    mode = "dataset verify --for-publish" if args.for_publish else "dataset verify"
    with verification_report(args.directory, mode) as report:
        _verify_managed(args, report)


def _verify_managed(args: argparse.Namespace, report: VerificationReport) -> None:
    # verify() reads the current metadata. Creating the handle without open()
    # lets it read dataset.yaml once, including when parsing fails.
    dataset = ManagedDataset(resolve_directory(args.directory))
    if args.for_publish:
        preview = dataset.verify(for_publish=True, output=args.output, force_resplit=args.force_resplit)
        _show_preview(preview, dataset.directory, report, force_resplit=args.force_resplit)
        if not preview.ready:
            raise Cveta2Error("Управляемый набор пока не готов к публикации.")
        return
    if args.output is not None or args.force_resplit:
        raise Cveta2Error("Для --output и --force-resplit укажите --for-publish.")
    result = dataset.verify()
    for issue in result.findings:
        report.issue(issue, blocker=issue.severity == "error", images=result.image_names)
    for blocker in result.blockers:
        _show_blocker(report, blocker)
    verdict = "Локальная проверка пройдена" if result.ready else "Локальная проверка не пройдена"
    report.show(
        f"{verdict} · {dataset.directory}. Строк — {result.row_count}, архивов — {result.archive_count}; "
        f"замечаний — {len(result.findings)}, блокирующих условий — {len(result.blockers)}."
    )
    if not result.ready:
        raise Cveta2Error("Управляемый набор не прошёл локальную проверку.")


def configure_managed_publish(parser: argparse.ArgumentParser) -> None:
    """Accept the draft directory and optional deliberate resplit."""
    parser.add_argument("directory", type=Path, help="Каталог черновика управляемого набора данных.")
    parser.add_argument("--force-resplit", action="store_true", help="Разрешить изменение опубликованных split.")


def run_managed_publish(args: argparse.Namespace) -> None:
    """Publish or reconcile one exact child and show the retained local diagnostics."""
    dataset = ManagedDataset(resolve_directory(args.directory))
    try:
        publication = dataset.publish(force_resplit=args.force_resplit)
    except ManagedPublicationError as error:
        if error.result is not None:
            sys.stderr.write(f"Отчёт: {error.result.report_path}\nCSV для проверки: {error.result.errors_csv}\n")
            sys.stderr.flush()
        raise
    version = f" · {publication.version}" if publication.version else ""
    sys.stdout.write(
        f"Опубликована версия ClearML {publication.dataset_id}{version}.\n"
        f"Отчёт: {dataset.directory / 'report.json'}\nCSV для проверки: {dataset.directory / 'errors.csv'}\n"
    )
    sys.stdout.flush()
