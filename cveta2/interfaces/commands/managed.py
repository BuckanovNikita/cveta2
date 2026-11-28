"""Russian presentation for managed dataset operations and shared selection."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TextIO

from cveta2.interfaces import managed_datasets
from cveta2.interfaces.commands._helpers import global_config_from_args
from cveta2.interfaces.commands._parsers import add_global_config_arg


def configure_managed(parser: argparse.ArgumentParser) -> None:
    """Declare the managed group without mapping override flags."""
    commands = parser.add_subparsers(dest="dataset_operation", required=True)
    for operation in (
        "list",
        "show",
        "versions",
        "fetch",
        "prepare",
        "diff",
        "report-errors",
        "publish",
    ):
        command = commands.add_parser(operation)
        command.add_argument("--config", type=Path, help="Личный файл конфигурации.")
        add_global_config_arg(command)
        command.add_argument("--json", action="store_true", help="Вывести только JSON в stdout, сообщения — в stderr.")
        if operation in {"show", "versions", "fetch", "prepare"}:
            command.add_argument("name", help="Имя набора из общего файла.")
        if operation in {"fetch", "prepare"}:
            command.add_argument("--output-dir", type=Path, required=True)
        if operation == "fetch":
            command.add_argument("--refresh", action="store_true", help="Прочитать аннотации заново.")
        if operation == "prepare":
            command.add_argument("csv", type=Path, help="CSV после пользовательского преобразования.")
            command.add_argument(
                "--source",
                type=Path,
                required=True,
                help="Каталог полного managed fetch.",
            )
            cleanup = command.add_mutually_exclusive_group()
            cleanup.add_argument(
                "--clean",
                action="store_true",
                dest="clean",
                default=True,
                help="Оставлено для совместимости: очистка включена по умолчанию.",
            )
            cleanup.add_argument(
                "--no-clean",
                action="store_false",
                dest="clean",
                help="Не удалять отклонённые строки: подготовка остановится, если очистка нужна.",
            )
            command.add_argument(
                "--first",
                action="store_true",
                help="Начать управляемую историю: последнюю версию без managed не использовать.",
            )
        if operation == "diff":
            command.add_argument("old", help="Каталог/CSV или ID версии ClearML.")
            command.add_argument("new", help="Каталог/CSV или ID версии ClearML.")
        if operation in {"report-errors", "publish"}:
            command.add_argument("prepared", type=Path, help="Каталог проверенной подготовки.")
        if operation == "publish":
            command.add_argument(
                "--force-resplit",
                action="store_true",
                help=(
                    "Разрешить split, отличный от опубликованного в родительской версии; "
                    "опубликованные назначения заменятся значениями из dataset.csv."
                ),
            )


def run_managed(args: argparse.Namespace) -> None:
    """Print the result as JSON; exit 1 for an unready preparation, 2 for a failed feedback delivery.

    An operational failure leaves stdout empty: the CLI boundary reports it with the
    status the command registry assigns to this group.
    """
    output = _stdout_for_json_only() if args.json else sys.stdout
    result, status = _dispatch(args)
    output.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    output.flush()
    if status:
        raise SystemExit(status)


def _stdout_for_json_only() -> TextIO:
    """Return the real stdout and leave descriptor 1 on stderr until the process ends.

    SDK worker threads and exit hooks can print after the operation has returned,
    through handlers bound to descriptor 1 before dispatch. The redirection is
    never undone, so only the returned stream reaches the caller's stdout.
    """
    if _redirection.stream is not None and sys.stdout is sys.stderr:
        # An earlier call in this process already moved descriptor 1; duplicating it again would yield stderr.
        return _redirection.stream
    sys.stdout.flush()
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    real_stdout = os.fdopen(os.dup(1), "w", encoding=encoding)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    if _redirection.stream is not None:
        # The host put its own stdout back since the last call; that duplicate is of no use any more.
        _redirection.stream.close()
    _redirection.stream = real_stdout
    return real_stdout


class _Redirection:
    """The caller's stdout, kept once descriptor 1 points at stderr."""

    stream: TextIO | None = None


_redirection = _Redirection()


def _dispatch(args: argparse.Namespace) -> tuple[object, int]:
    """Dispatch typed public operations; APIs never prompt."""
    options = {"config_path": args.config, "project_config": global_config_from_args(args)}
    result: object
    operation = args.dataset_operation
    if operation == "list":
        result = managed_datasets.list_datasets(**options)
    elif operation == "show":
        result = managed_datasets.show_dataset(args.name, **options)
    elif operation == "versions":
        result = managed_datasets.dataset_versions(args.name, **options)
    elif operation == "fetch":
        result = managed_datasets.fetch_dataset(args.name, output_dir=args.output_dir, refresh=args.refresh, **options)
    elif operation == "prepare":
        prepared = managed_datasets.prepare_managed_dataset(
            args.name,
            args.csv,
            source=args.source,
            output_dir=args.output_dir,
            clean=args.clean,
            first=args.first,
            **options,
        )
        return prepared.model_dump(mode="json"), 0 if prepared.ready else 1
    elif operation == "diff":
        result = managed_datasets.compare_datasets(args.old, args.new, **options)
    elif operation == "report-errors":
        report = managed_datasets.report_dataset_errors(args.prepared, **options)
        return report.model_dump(mode="json"), 2 if report.failed else 0
    else:
        publication = managed_datasets.publish_dataset(args.prepared, force_resplit=args.force_resplit, **options)
        result = {"dataset_id": publication.dataset_id, "version": publication.version}
    return result, 0
