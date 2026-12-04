"""CLI binding for incremental managed updates."""

import argparse
import sys
from pathlib import Path

from cveta2.composition.managed import expected_parent
from cveta2.interfaces.managed_dataset import ManagedDataset


def configure_managed_update(parser: argparse.ArgumentParser) -> None:
    """Accept an exact remote parent or a local draft and extended output selection."""
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("reference", nargs="?", help="Проект[/Подпроект...]/Имя набора ClearML.")
    group.add_argument("--from-version", dest="version_id")
    group.add_argument("--from-dir", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--raw", action="store_true")
    parser.add_argument("--save-tasks", action="store_true")
    parser.add_argument(
        "--no-skip-validation",
        action="store_true",
        help="Не принимать готовую разметку в CVAT перед чтением источников.",
    )


def run_managed_update(args: argparse.Namespace) -> None:
    """Install a fresh generation and leave the input draft available."""
    skip_validation = not args.no_skip_validation
    if args.from_dir is not None:
        dataset = ManagedDataset(args.from_dir).update(
            output=args.output, raw=args.raw, save_tasks=args.save_tasks, skip_validation=skip_validation
        )
    else:
        dataset = ManagedDataset.update_from(
            args.reference,
            version_id=args.version_id,
            output=args.output,
            raw=args.raw,
            save_tasks=args.save_tasks,
            skip_validation=skip_validation,
        )
    parent = expected_parent(dataset.directory) or "нет"
    sys.stdout.write(f"Родительская версия ClearML: {parent}\nОбновлённый черновик: {dataset.directory}\n")
