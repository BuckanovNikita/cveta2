"""CLI binding for the first managed fetch."""

import argparse
import sys
from pathlib import Path

from cveta2.domain.managed.checkout import is_directory_name
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.interfaces.managed_dataset import ManagedDataset


def configure_managed_init(parser: argparse.ArgumentParser) -> None:
    """Accept an ordered list of sources and the future ClearML destination."""
    parser.add_argument("directory", type=Path)
    parser.add_argument("--clearml-project", required=True)
    parser.add_argument("--dataset-name", required=True)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--source", action="append", required=True, help="Источник cvat:ID или s3://bucket/key.csv.")
    parser.add_argument("--raw", action="store_true")
    parser.add_argument("--save-tasks", action="store_true")
    parser.add_argument(
        "--no-skip-validation",
        action="store_true",
        help="Не принимать готовую разметку в CVAT перед чтением источников.",
    )


def run_managed_init(args: argparse.Namespace) -> None:
    """Fetch all sources and report the directory available for review."""
    if not is_directory_name(args.dataset_name):
        raise ManagedDatasetError("Укажите в --dataset-name имя набора без разделителей пути.")
    dataset = ManagedDataset.init(
        args.directory,
        reference=f"{args.clearml_project}/{args.dataset_name}",
        api_url=args.api_url,
        sources=args.source,
        raw=args.raw,
        save_tasks=args.save_tasks,
        skip_validation=not args.no_skip_validation,
    )
    sys.stdout.write(f"Черновик готов: {dataset.directory}\n")
