"""Inventory, annotation reads and annotation promotion for the managed source adapters."""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import pandas as pd

from cveta2.domain.class_registry import ApiClass
from cveta2.domain.managed.metadata import CvatProjectSource, ManagedSource
from cveta2.domain.managed.snapshot import ObservedSource


class ManagedSourceReader(Protocol):
    """Observe metadata independently of reading one task or one CSV body, and promote completed annotation."""

    @property
    def roots(self) -> Sequence[Sequence[Path]]:
        """Return ordered project cache directories inspected for this fetch."""
        ...

    def fetch_registry(self, url: str) -> list[ApiClass]:
        """Fetch all current class records from the configured registry."""
        ...

    def promote_completed(self, sources: Sequence[CvatProjectSource]) -> None:
        """Promote completed annotation in the given CVAT projects, in order, before any of them is inspected."""
        ...

    def inspect(self, source: ManagedSource) -> ObservedSource:
        """Observe the source's identifiers and current inventory."""
        ...

    def read(self, source: ObservedSource, task_id: int | None = None) -> tuple[ObservedSource, pd.DataFrame]:
        """Read an exact object or task and record the identity actually fetched."""
        ...
