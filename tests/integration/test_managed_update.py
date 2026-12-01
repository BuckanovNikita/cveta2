"""Incremental managed updates against run-owned CVAT tasks and a versioned MinIO object."""

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import pandas as pd
import pytest

from cveta2 import ManagedDataset
from cveta2.adapters.cvat.sdk_adapter import SdkCvatApiAdapter
from cveta2.adapters.files.managed import read_snapshot
from cveta2.adapters.s3 import managed_csv
from cveta2.adapters.s3.utils import make_s3_client
from cveta2.composition.client import CvatClient
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.snapshot import ObservedObject, ObservedProject
from tests.integration.test_e2e import _two_job_task_with_boxes
from tests.integration.test_live_shared_cache import _oracle, _set_jobs
from tests.integration.test_managed_dataset import Scenario, _csv_object, _first_fetch, scenario
from tests.integration.test_upload import IMAGE_NAMES

__all__ = ["scenario"]

if TYPE_CHECKING:
    from cveta2.application.ports.dtos import RawAnnotations


@dataclass
class BodyReads:
    """Annotation body reads at the CVAT adapter and GET calls on the MinIO client."""

    tasks: list[int] = field(default_factory=list)
    jobs: list[int] = field(default_factory=list)
    objects: list[str] = field(default_factory=list)

    def attach(self, patch: pytest.MonkeyPatch) -> None:
        """Observe actual reads and preserve their SDK implementations and responses."""
        task_read = SdkCvatApiAdapter.get_task_annotations
        job_read = SdkCvatApiAdapter.get_job_annotations
        client = make_s3_client()
        object_read = client.get_object

        def task_body(adapter: SdkCvatApiAdapter, task_id: int) -> "RawAnnotations":
            self.tasks.append(task_id)
            return task_read(adapter, task_id)

        def job_body(adapter: SdkCvatApiAdapter, job_id: int) -> "RawAnnotations":
            self.jobs.append(job_id)
            return job_read(adapter, job_id)

        def object_body(**params: Any) -> Any:
            self.objects.append(f"s3://{params['Bucket']}/{params['Key']}")
            return object_read(**params)

        patch.setattr(SdkCvatApiAdapter, "get_task_annotations", task_body)
        patch.setattr(SdkCvatApiAdapter, "get_job_annotations", job_body)
        patch.setattr(client, "get_object", object_body)
        patch.setattr(managed_csv, "make_s3_client", lambda: client)

    def reset(self) -> None:
        self.tasks.clear()
        self.jobs.clear()
        self.objects.clear()

    def check(self, result: ManagedDataset, *, tasks: set[int], objects: list[str]) -> None:
        """Check which task or job bodies and CSV objects crossed the service boundary."""
        snapshot = read_snapshot(result.directory)
        owners = {
            job.job_id: task.task_id
            for source in snapshot.sources
            if isinstance(source, ObservedProject)
            for task in source.tasks
            for job in task.jobs
        }
        assert set(self.tasks) | {owners[job] for job in self.jobs} == tasks
        assert len(self.tasks) == len(set(self.tasks))
        assert len(self.jobs) == len(set(self.jobs))
        assert self.objects == objects

    def update(self, parent: ManagedDataset, output: Path, *, tasks: set[int], objects: list[str]) -> ManagedDataset:
        self.reset()
        result = parent.update(output=output)
        self.check(result, tasks=tasks, objects=objects)
        return result


def replacement_reads(parent: ManagedDataset, uri: str) -> list[str]:
    """Expect a second GET when the previous generation pins a readable MinIO version."""
    source = next(s for s in read_snapshot(parent.directory).sources if isinstance(s, ObservedObject) and s.uri == uri)
    return [uri, uri] if source.version_id else [uri]


def _csv(dataset: ManagedDataset) -> pd.DataFrame:
    return pd.read_csv(dataset.directory / "dataset.csv", dtype=str, keep_default_na=False)


def _remove_one(dataset: ManagedDataset) -> None:
    rows = _csv(dataset)
    rows["split"] = rows.image_name.map(lambda name: "val" if name == IMAGE_NAMES[1] else "train")
    rows.loc[rows.image_name != IMAGE_NAMES[0]].to_csv(dataset.directory / "dataset.csv", index=False)


def _replace_csv(fixture: Scenario, *, collide: bool = False) -> None:
    parts = urlsplit(fixture.object_uri)
    name = IMAGE_NAMES[0] if collide else IMAGE_NAMES[5]
    extra = pd.read_csv(io.BytesIO(_csv_object(name, parts.netloc)))
    if collide:
        extra["image_width"] += 1
    original = pd.read_csv(io.BytesIO(_csv_object(IMAGE_NAMES[4], parts.netloc)))
    data = pd.concat([original, extra], ignore_index=True).to_csv(index=False).encode()
    _oracle().put_object(Bucket=parts.netloc, Key=parts.path[1:], Body=data)


def _check_jobs_and_fallback(base: ManagedDataset, fixture: Scenario, reads: BodyReads, output: Path) -> ManagedDataset:
    old, winning = fixture.tasks
    _set_jobs(old, stage="validation", state="in progress")
    moved = reads.update(base, output / "job-moved", tasks={old, winning}, objects=[fixture.object_uri])
    pd.testing.assert_frame_equal(_csv(base), _csv(moved))
    assert not read_snapshot(base.directory).same_source_history(read_snapshot(moved.directory))
    in_progress = pd.read_csv(moved.directory / "extended/in_progress.csv.tar.gz")
    assert set(in_progress.task_id) == {old}
    _set_jobs(old, stage="acceptance", state="completed")
    finished = reads.update(moved, output / "job-finished", tasks={old, winning}, objects=[fixture.object_uri])
    assert pd.read_csv(finished.directory / "extended/in_progress.csv.tar.gz").empty
    with CvatClient(fixture.config) as client:
        client.delete_task(winning)
    fallback = reads.update(finished, output / "fallback", tasks={old}, objects=[fixture.object_uri])
    rows = _csv(fallback)
    assert set(rows.loc[rows.image_name.isin(IMAGE_NAMES[:4]), "task_id"]) == {str(old)}
    assert rows.loc[rows.image_name == IMAGE_NAMES[1], "split"].tolist() == ["val"]
    assert winning not in {
        task.task_id
        for source in read_snapshot(fallback.directory).sources
        if isinstance(source, ObservedProject)
        for task in source.tasks
    }
    return fallback


def run_incremental_updates(root: Path, fixture: Scenario, patch: pytest.MonkeyPatch) -> None:
    """Replay curation, unchanged reads, job history, fallback, restoration and collision."""
    patch.setenv("CVETA2_DISABLE_CACHE", "true")
    dataset = _first_fetch(root / "initial", fixture)
    _remove_one(dataset)
    reads = BodyReads()
    reads.attach(patch)
    unchanged = reads.update(dataset, root / "same", tasks=set(), objects=[])
    pd.testing.assert_frame_equal(_csv(dataset), _csv(unchanged))
    _replace_csv(fixture)
    replaced = reads.update(
        unchanged,
        root / "s3-replaced",
        tasks=set(fixture.tasks),
        objects=replacement_reads(unchanged, fixture.object_uri),
    )
    rows = _csv(replaced)
    assert IMAGE_NAMES[0] not in set(rows.image_name)
    assert rows.loc[rows.image_name == IMAGE_NAMES[5], "split"].tolist() == [""]
    fallback = _check_jobs_and_fallback(replaced, fixture, reads, root)
    _remove_one(fallback)
    newer = _two_job_task_with_boxes(fixture.config, fixture.projects[1], fixture.storage_id, "review-restores-image")
    restored = reads.update(fallback, root / "restored", tasks={fixture.tasks[0], newer}, objects=[fixture.object_uri])
    rows = _csv(restored)
    assert set(rows.loc[rows.image_name.isin(IMAGE_NAMES[:4]), "task_id"]) == {str(newer)}
    assert rows.loc[rows.image_name == IMAGE_NAMES[0], "split"].tolist() == [""]
    assert rows.loc[rows.image_name == IMAGE_NAMES[1], "split"].tolist() == ["val"]
    before = (restored.directory / "tasks.yaml").read_bytes()
    _replace_csv(fixture, collide=True)
    with pytest.raises(ManagedDatasetError, match="Conflicting dimensions") as conflict:
        restored.update(output=root / "invalid")
    assert IMAGE_NAMES[0] in str(conflict.value)
    assert fixture.object_uri in str(conflict.value)
    assert str(fixture.projects[1]) in str(conflict.value)
    assert (restored.directory / "tasks.yaml").read_bytes() == before
    assert not (root / "invalid").exists()


def test_incremental_source_history_and_transfers(
    tmp_path: Path, scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_incremental_updates(tmp_path, scenario, monkeypatch)
