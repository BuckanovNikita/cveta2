"""Command-line presentation for managed datasets."""

import argparse
import shlex
import sys
from pathlib import Path

from cveta2.composition.managed import resolve_directory
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.managed_dataset import ManagedDataset


def configure_managed_get(parser: argparse.ArgumentParser) -> None:
    """Accept an exact project/name reference or one ClearML version ID."""
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("reference", nargs="?", help="Проект[/Подпроект...]/Имя набора ClearML.")
    selector.add_argument("--from-version", dest="version_id", help="Идентификатор версии ClearML.")
    parser.add_argument("--output", type=Path, help="Каталог копии (по умолчанию имя набора).")


def run_managed_get(args: argparse.Namespace) -> None:
    """Download a writable managed checkout without prompting."""
    dataset = ManagedDataset.get(args.reference, version_id=args.version_id, output=args.output)
    sys.stderr.write(
        f"Рабочая копия сохранена в {dataset.directory}.\ncveta2 dataset verify {shlex.quote(str(dataset.directory))}\n"
    )
    sys.stderr.flush()


def configure_managed_verify(parser: argparse.ArgumentParser) -> None:
    """Accept the directory holding the managed payload."""
    parser.add_argument("directory", type=Path, help="Каталог управляемого набора данных.")


def run_managed_verify(args: argparse.Namespace) -> None:
    """Verify the dataset offline and report diagnostics to stderr."""
    # verify() reads the current metadata. Creating the handle without open()
    # lets it read dataset.yaml once, including when parsing fails.
    dataset = ManagedDataset(resolve_directory(args.directory))
    result = dataset.verify()
    for issue in result.findings:
        row = f" (строка {issue.row_position + 2})" if issue.row_position is not None else ""
        sys.stderr.write(f"{issue.code}{row}: {issue.message}\n")
    for blocker in result.blockers:
        sys.stderr.write(f"{blocker}\n")
    sys.stderr.write(
        f"Локальная проверка {dataset.directory} завершена. "
        f"Строк — {result.row_count}, архивов — {result.archive_count}.\n"
    )
    sys.stderr.flush()
    if not result.ready:
        raise Cveta2Error("Управляемый набор не прошёл локальную проверку.")
