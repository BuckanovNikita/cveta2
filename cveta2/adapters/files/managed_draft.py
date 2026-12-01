"""Serialize one complete generation into an uninstalled staging directory."""

from pathlib import Path

import yaml

from cveta2.adapters.files.managed_archives import write_extended_csv
from cveta2.application.ports.managed_progress import Phase
from cveta2.domain.managed.merge import ManagedFetch
from cveta2.domain.managed.metadata import ManagedDatasetError, ManagedDefinition
from cveta2.domain.output import CSV_WRITE_OPTIONS


def write_draft(
    directory: Path,
    definition: ManagedDefinition,
    fetched: ManagedFetch,
    phase: Phase,
) -> None:
    """Write all declared files before the directory becomes visible."""
    try:
        for name, model in (("dataset.yaml", definition), ("tasks.yaml", fetched.snapshot)):
            with phase(f"Запись {name}"):
                (directory / name).write_text(
                    yaml.safe_dump(
                        model.model_dump(mode="json", exclude_unset=True), sort_keys=False, allow_unicode=True
                    ),
                    encoding="utf-8",
                )
        with phase("Запись dataset.csv"):
            fetched.rows.to_csv(directory / "dataset.csv", **CSV_WRITE_OPTIONS)
        for path, table in fetched.tables.items():
            write_extended_csv(directory, path, table, phase=phase)
    except OSError as error:
        raise ManagedDatasetError(f"Cannot write managed draft {directory}: {error}") from error
