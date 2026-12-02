"""Registry identity and class presence for managed dataset publication."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cveta2.domain.bundle.classes import reconcile_classes
from cveta2.domain.managed.metadata import FrozenClass

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import pandas as pd

    from cveta2.domain.bundle.models import ApiClass, ClassInfo


def publication_classes(records: Sequence[ApiClass], previous: Mapping[str, FrozenClass]) -> dict[str, ClassInfo]:
    """Canonical classes plus unambiguous aliases identified by registry number."""
    current = reconcile_classes({}, records).classes
    result = {}
    for name, info in current.items():
        old = previous.get(str(info.prod_id))
        aliases = [old.name] if old is not None and old.name not in current else []
        result[name] = info.model_copy(update={"alt_names": aliases})
    return result


def freeze_classes(records: Sequence[ApiClass], clean_rows: pd.DataFrame) -> dict[str, FrozenClass]:
    """Freeze every registry number and its object presence in the cleaned rows."""
    classes = publication_classes(records, {})
    present = (
        set(clean_rows.loc[clean_rows["instance_shape"].eq("box"), "instance_label"])
        if {"instance_shape", "instance_label"}.issubset(clean_rows.columns)
        else set()
    )
    return {str(info.prod_id): FrozenClass(name=name, is_empty=name not in present) for name, info in classes.items()}
