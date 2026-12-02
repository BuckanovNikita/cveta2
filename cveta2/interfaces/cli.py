"""CLI entry point for cveta2."""

import argparse
import sys
from contextlib import nullcontext
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cveta2.composition.runtime import cli_external_failures
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.commands.convert import configure_convert, run_convert
from cveta2.interfaces.commands.doctor import configure_doctor, run_doctor
from cveta2.interfaces.commands.fetch import (
    configure_fetch,
    configure_fetch_task,
    run_fetch,
    run_fetch_task,
)
from cveta2.interfaces.commands.ignore import configure_ignore, run_ignore
from cveta2.interfaces.commands.labels import configure_labels, run_labels
from cveta2.interfaces.commands.managed import (
    configure_managed_get,
    configure_managed_publish,
    configure_managed_verify,
    run_managed_get,
    run_managed_publish,
    run_managed_verify,
)
from cveta2.interfaces.commands.managed_init import configure_managed_init, run_managed_init
from cveta2.interfaces.commands.managed_update import configure_managed_update, run_managed_update
from cveta2.interfaces.commands.merge import configure_merge, run_merge
from cveta2.interfaces.commands.s3_sync import configure_s3_sync, run_s3_sync
from cveta2.interfaces.commands.setup import configure_setup, run_setup
from cveta2.interfaces.commands.task_ops import (
    configure_task_delete,
    configure_task_drop_label,
    configure_task_mark_deleted,
    configure_task_status,
    run_task_delete,
    run_task_drop_label,
    run_task_mark_deleted,
    run_task_status,
)
from cveta2.interfaces.commands.upload import configure_upload, run_upload
from cveta2.interfaces.commands.verification import (
    configure_upload_dataset,
    configure_verify,
    run_upload_dataset,
    run_verify,
)
from cveta2.interfaces.commands.whats_new import configure_whats_new, run_whats_new
from cveta2.interfaces.managed_progress import command_progress

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """One CLI command and its argument configuration and handler."""

    name: str
    help: str
    handler: "Callable[[argparse.Namespace], None] | None" = None
    configure: "Callable[[argparse.ArgumentParser], None] | None" = None
    subcommands: "tuple[CommandSpec, ...]" = ()


def _command_specs() -> "tuple[CommandSpec, ...]":
    """Build the command registry.

    Built at call time (inside ``CliApp.__init__``) so that tests
    patching ``cveta2.interfaces.cli.run_*`` see their mocks captured.
    """
    return (
        CommandSpec(
            "dataset",
            "Работа с управляемыми наборами данных.",
            subcommands=(
                CommandSpec(
                    "update",
                    "Обновить черновик по изменённым источникам.",
                    run_managed_update,
                    configure_managed_update,
                ),
                CommandSpec(
                    "get",
                    "Получить рабочую копию версии ClearML.",
                    run_managed_get,
                    configure_managed_get,
                ),
                CommandSpec(
                    "init", "Получить первый черновик из источников.", run_managed_init, configure_managed_init
                ),
                CommandSpec(
                    "verify",
                    "Проверить управляемый набор локально.",
                    run_managed_verify,
                    configure_managed_verify,
                ),
                CommandSpec(
                    "publish", "Проверить и опубликовать черновик.", run_managed_publish, configure_managed_publish
                ),
            ),
        ),
        CommandSpec(
            "verify",
            "Проверить CSV или подготовить набор.",
            run_verify,
            configure_verify,
        ),
        CommandSpec(
            "upload-dataset",
            "Опубликовать проверенный набор в ClearML.",
            run_upload_dataset,
            configure_upload_dataset,
        ),
        CommandSpec(
            "fetch",
            "Fetch all project bbox annotations and deleted images.",
            run_fetch,
            configure_fetch,
        ),
        CommandSpec(
            "fetch-task",
            "Fetch bbox annotations for specific task(s) in a project.",
            run_fetch_task,
            configure_fetch_task,
        ),
        CommandSpec(
            "setup",
            "Подключить личную конфигурацию к общей и проверить доступ к CVAT и каталогам кэша.",
            run_setup,
            configure_setup,
        ),
        CommandSpec(
            "s3-sync",
            "Sync one project’s S3 images to the shared cache folders.",
            run_s3_sync,
            configure_s3_sync,
        ),
        CommandSpec(
            "upload",
            "Create a CVAT task from dataset.csv: filter classes, upload images to S3, create task with cloud storage.",
            run_upload,
            configure_upload,
        ),
        CommandSpec(
            "merge",
            "Merge two dataset CSV files. For images in both, new annotations win.",
            run_merge,
            configure_merge,
        ),
        CommandSpec(
            "ignore",
            "Manage the per-project ignore list of tasks (excluded from fetch output).",
            run_ignore,
            configure_ignore,
        ),
        CommandSpec(
            "labels",
            "List and interactively edit project labels. Includes safety checks before label deletion.",
            run_labels,
            configure_labels,
        ),
        CommandSpec(
            "convert",
            "Convert between cveta2 CSV and YOLO/COCO detection formats.",
            run_convert,
            configure_convert,
        ),
        CommandSpec(
            "task",
            "Task write operations: mark-deleted, drop-label, delete, status.",
            subcommands=(
                CommandSpec(
                    "mark-deleted",
                    "Mark task frames as deleted by frame ID and/or image name.",
                    run_task_mark_deleted,
                    configure_task_mark_deleted,
                ),
                CommandSpec(
                    "drop-label",
                    "Delete all annotations with the given label from a task.",
                    run_task_drop_label,
                    configure_task_drop_label,
                ),
                CommandSpec(
                    "delete",
                    "Delete a task permanently.",
                    run_task_delete,
                    configure_task_delete,
                ),
                CommandSpec(
                    "status",
                    "Set stage and/or state for all jobs of a task.",
                    run_task_status,
                    configure_task_status,
                ),
            ),
        ),
        CommandSpec(
            "doctor",
            "Check configuration and cache health.",
            run_doctor,
            configure_doctor,
        ),
        CommandSpec(
            "whats-new",
            "List tasks completed after the tasks in a fetched dataset CSV.",
            run_whats_new,
            configure_whats_new,
        ),
    )


def _register(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
    spec: "CommandSpec",
) -> None:
    """Register one command spec (and its nested subcommands) on *subparsers*."""
    parser = subparsers.add_parser(spec.name, help=spec.help)
    if spec.configure is not None:
        spec.configure(parser)
    if spec.subcommands:
        nested = parser.add_subparsers(dest="action", required=True)
        for sub in spec.subcommands:
            _register(nested, sub)
    else:
        parser.set_defaults(handler=spec.handler)


class CliApp:
    """Command-line interface for cveta2."""

    def __init__(self) -> None:
        """Initialize parser and command definitions."""
        self._parser = self._build_parser()

    def _build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            description="CVAT project utilities.",
        )
        try:
            installed_version = version("cveta2")
        except PackageNotFoundError:
            # A checkout can run with just the dependencies installed.
            installed_version = "cveta2 (uninstalled source tree)"
        parser.add_argument("--version", action="version", version=installed_version)
        subparsers = parser.add_subparsers(dest="command", required=True)
        for spec in _command_specs():
            _register(subparsers, spec)
        return parser

    def _run_command(self, args: argparse.Namespace) -> None:
        """Dispatch parsed args to the target command implementation.

        Domain errors (:class:`Cveta2Error`), configuration validation errors
        and operating-system errors (:class:`OSError`, named by class) raised by any command surface
        here as a clean ``sys.exit`` message with status 1, so individual
        commands never embed exit plumbing. External SDK failures (S3) are translated to such
        errors first; the Python API keeps raising them unchanged.
        """
        handler: Callable[[argparse.Namespace], None] = args.handler
        try:
            with cli_external_failures(), command_progress() if args.command == "dataset" else nullcontext():
                handler(args)
        except (Cveta2Error, ValidationError, OSError) as error:
            if isinstance(error, Cveta2Error):
                sys.exit(str(error))
            if isinstance(error, OSError):
                sys.exit(f"Ошибка ввода-вывода: {type(error).__name__}: {error}")
            sys.exit(f"Некорректная конфигурация: {_invalid_fields(error)}. Проверьте YAML и переменные окружения.")

    def run(self, argv: list[str] | None = None) -> None:
        """Run the CLI with the given arguments."""
        args = self._parser.parse_args(argv)
        self._run_command(args)


def _invalid_fields(error: ValidationError) -> str:
    """Name each refused field and its rule, never the value that was supplied."""
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    )


def main(argv: list[str] | None = None) -> None:
    """Compatibility entry point for setuptools/CLI wrappers."""
    CliApp().run(argv)


if __name__ == "__main__":
    main()
