"""Reconstruct selected CVAT task contributions from the prior local generation."""

from dataclasses import dataclass, field

import pandas as pd

from cveta2.domain.managed.merge import concatenate, source_row_digest
from cveta2.domain.managed.snapshot import FrameEvidence, ObservedTask
from cveta2.domain.models import CSV_COLUMNS
from cveta2.domain.verification.cells import explicitly_true, is_missing, nonnegative_id

type FrameKey = tuple[int, str, bool]


def frame_keys(frame: pd.DataFrame) -> set[FrameKey]:
    """Identify the task/image groups represented in an extended table."""
    return {
        (key, str(name), shape == "deleted")
        for task, name, shape in frame.reindex(columns=["task_id", "image_name", "instance_shape"]).itertuples(
            index=False, name=None
        )
        if (key := nonnegative_id(task)) is not None
    }


@dataclass
class StoredTaskRows:
    """Local source row groups indexed by task and their fetch-time digest."""

    groups: dict[tuple[FrameKey, str], pd.DataFrame] = field(default_factory=dict)

    def index(self, frame: pd.DataFrame) -> None:
        """Index whole-image groups independently in each available table."""
        if frame.empty or "task_id" not in frame:
            return
        rows = frame.reindex(columns=list(CSV_COLUMNS)).copy()
        ids = pd.Series([nonnegative_id(value) for value in rows.task_id], index=rows.index, dtype=object)
        for (task, name, deleted), group in rows.groupby(
            [ids, "image_name", rows["instance_shape"].eq("deleted")], sort=False
        ):
            key = int(str(task)), str(name), bool(deleted)
            digest = source_row_digest(group)
            prepared = group.copy()
            prepared["task_completed"] = [
                None if is_missing(value) else explicitly_true(value) for value in group.task_completed
            ]
            self.groups.setdefault((key, digest), prepared)

    def reconstruct(self, task: ObservedTask) -> tuple[pd.DataFrame, dict[FrameKey, FrameEvidence]]:
        """Supply indexed bodies and minimal partition inputs for missing annotations."""
        body = []
        missing = {}
        for evidence in task.frames or []:
            key = task.task_id, evidence.image_name, evidence.deleted
            found = self.groups.get((key, evidence.source_digest)) if evidence.source_digest else None
            if found is not None:
                body.append(found)
                continue
            missing[key] = evidence
            record = {
                "image_name": evidence.image_name,
                "image_width": evidence.width,
                "image_height": evidence.height,
                "task_id": task.task_id,
                "task_name": "",
                "frame_id": 0,
                "instance_shape": "deleted" if evidence.deleted else "none",
                "task_completed": evidence.completed,
                "job_stage": "acceptance" if evidence.completed else "annotation",
                "job_state": "completed" if evidence.completed else "new",
            }
            body.append(pd.DataFrame([record], columns=list(CSV_COLUMNS)))
        return concatenate(body), missing
