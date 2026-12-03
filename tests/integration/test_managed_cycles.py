"""Replay unattended update decisions against CVAT, MinIO and exact ClearML children."""

from __future__ import annotations

import io
import json
import os
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any, Literal, override
from urllib.parse import urlsplit

import pandas as pd

from cveta2 import ManagedDataset
from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.files.managed import read_classes, read_snapshot
from cveta2.composition.client import CvatClient
from tests.integration.test_live_shared_cache import _oracle, _set_jobs
from tests.integration.test_managed_dataset import Scenario, _csv_object, _first_fetch, scenario
from tests.integration.test_managed_update import BodyReads
from tests.integration.test_upload import IMAGE_NAMES

__all__ = ["scenario"]

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    import pytest

    from cveta2.domain.managed.publication import ManagedPublicationPreview


@dataclass
class _Registry:
    """A run-owned class registry whose request log shows every call the product sends to it."""

    url: str
    document: Path
    requests: list[str] = field(default_factory=list)

    def rename(self, old: str, new: str | None = None) -> str:
        records = json.loads(self.document.read_bytes())
        match = next(record for record in records if record["name"] == old)
        match["name"] = new or f"{old}-renamed"
        self.document.write_text(json.dumps(records))
        return str(match["name"])


class _LoggedHandler(SimpleHTTPRequestHandler):
    """Serve the registry document and log each answered request line with its status."""

    def __init__(self, *args: Any, log: list[str], **options: Any) -> None:
        self.log = log
        super().__init__(*args, **options)

    @override
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        del size
        self.log.append(f"{self.requestline} {code}")


@contextmanager
def _mutable_registry(directory: Path) -> Iterator[_Registry]:
    """Serve a run-owned copy of the stand registry so its health fixture stays valid."""
    directory.mkdir()
    document = directory / "classes.json"
    initial = HttpClassApi().fetch(os.environ["CLASS_API_URL"])
    document.write_text(json.dumps([record.model_dump(mode="json") for record in initial]))
    log: list[str] = []
    handler = partial(_LoggedHandler, log=log, directory=str(directory))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            yield _Registry(f"http://127.0.0.1:{server.server_port}/classes.json", document, log)
        finally:
            server.shutdown()
            worker.join(timeout=5)
            assert not worker.is_alive()


def _versions(fixture: Scenario) -> set[str]:
    from clearml import Dataset

    project, name = fixture.reference.rsplit("/", 1)
    return {
        str(row["id"])
        for row in Dataset.list_datasets(
            dataset_project=project, only_completed=False, recursive_project_search=False, include_archived=True
        )
        if row["name"] == name and row["project"] == project
    }


def _tasks(fixture: Scenario) -> set[int]:
    with CvatClient(fixture.config) as client:
        return {task.id for project in fixture.projects for task in client.api.get_project_tasks(project)}


def _same_payload(parent: ManagedDataset, staged: ManagedDataset) -> bool:
    prior = read_snapshot(parent.directory)
    current = read_snapshot(staged.directory)
    return (
        parent.metadata == staged.metadata
        and all(
            (parent.directory / name).read_bytes() == (staged.directory / name).read_bytes()
            for name in ("dataset.csv", "classes.yaml")
        )
        and prior.same_source_history(current)
        and all(
            (parent.directory / path).read_bytes() == (staged.directory / path).read_bytes()
            for path in current.extended.archives
        )
    )


@dataclass
class Cycle:
    """The test operator pins each parent and publishes only a validated meaningful change."""

    root: Path
    fixture: Scenario
    parent: ManagedDataset
    version: str
    reads: BodyReads

    def update(self, label: str, *, fetched: set[int], objects: list[str]) -> ManagedDataset:
        before = _versions(self.fixture)
        task_ids = _tasks(self.fixture)
        self.reads.reset()
        draft = ManagedDataset.update_from(
            version_id=self.version, output=self.root / label, raw=True, save_tasks=True, skip_validation=False
        )
        self.reads.check(draft, tasks=fetched, objects=objects)
        assert _versions(self.fixture) == before
        assert _tasks(self.fixture) == task_ids
        assert read_snapshot(draft.directory).expected_parent == self.version
        return draft

    def assess(
        self, draft: ManagedDataset
    ) -> tuple[Literal["held", "failed", "unchanged", "published"], ManagedPublicationPreview]:
        from clearml import Dataset

        before = _versions(self.fixture)
        tasks = _tasks(self.fixture)
        preview = draft.verify(for_publish=True)
        assert preview.report_path.is_file()
        assert preview.errors_csv.is_file()
        if preview.changes.quarantined_images:
            outcome: Literal["held", "failed", "unchanged", "published"] = "held"
        elif not preview.ready:
            outcome = "failed"
        else:
            assert preview.preview_directory is not None
            staged = ManagedDataset.open(preview.preview_directory)
            if _same_payload(self.parent, staged):
                outcome = "unchanged"
            else:
                outcome = "published"
                child = draft.publish()
                assert child.dataset_id not in before
                remote = Dataset.get(dataset_id=child.dataset_id)
                assert remote.is_final()
                assert remote.get_dependency_graph()[child.dataset_id] == [self.version]
                self.version = child.dataset_id
                self.parent = ManagedDataset.get(version_id=self.version, output=self.root / f"checkout-{self.version}")
                assert self.parent.verify().ready
        assert _versions(self.fixture) == (before | {self.version})
        assert _tasks(self.fixture) == tasks
        summary = {
            "dataset": self.fixture.reference,
            "draft": str(draft.directory),
            "outcome": outcome,
            "expected_parent": preview.expected_parent,
            "current_version": self.version,
            "blockers": preview.blockers,
            "missing_splits": preview.changes.missing_split_images,
            "quarantined_images": preview.changes.quarantined_images,
        }
        sys.stderr.write(json.dumps(summary, ensure_ascii=False) + "\n")
        sys.stderr.flush()
        return outcome, preview


def _start(root: Path, fixture: Scenario, observer: BodyReads) -> Cycle:
    initial = _first_fetch(root / "first", fixture)
    path = initial.directory / "dataset.csv"
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows["split"] = rows.image_name.map(lambda name: "val" if name == IMAGE_NAMES[3] else "train")
    rows.to_csv(path, index=False)
    assert not _versions(fixture)
    first = initial.publish()
    assert _versions(fixture) == {first.dataset_id}
    downloaded = ManagedDataset.get(version_id=first.dataset_id, output=root / "first-checkout")
    assert downloaded.verify().ready
    return Cycle(root, fixture, downloaded, first.dataset_id, observer)


def _source_csv(fixture: Scenario, *, quarantine: str | None = None) -> None:
    parts = urlsplit(fixture.object_uri)
    contents = pd.concat(
        [pd.read_csv(io.BytesIO(_csv_object(name, parts.netloc))) for name in IMAGE_NAMES[4:6]], ignore_index=True
    )
    if quarantine:
        contents.loc[contents.image_name == quarantine, "bbox_x_br"] = -10
    _oracle().put_object(Bucket=parts.netloc, Key=parts.path[1:], Body=contents.to_csv(index=False).encode())


def _check_quarantines(cycle: Cycle) -> None:
    new, existing = IMAGE_NAMES[5], IMAGE_NAMES[4]
    for name in (new, existing):
        _source_csv(cycle.fixture, quarantine=name)
        held = cycle.update(f"quarantine-{name}", fetched=set(), objects=[cycle.fixture.object_uri])
        outcome, review = cycle.assess(held)
        assert outcome == "held"
        assert review.changes.quarantined_images == (name,)
        errors = pd.read_csv(review.errors_csv, dtype=str, keep_default_na=False)
        assert set(errors.image_name) == {name}
        assert "new" in set(errors.issue_state)
    _source_csv(cycle.fixture)
    draft = cycle.update("missing-split", fetched=set(), objects=[cycle.fixture.object_uri])
    outcome, review = cycle.assess(draft)
    assert outcome == "failed"
    assert review.changes.missing_split_images == (new,)
    path = draft.directory / "dataset.csv"
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert rows.loc[rows.image_name == new, "split"].tolist() == [""]
    rows.loc[rows.image_name == new, "split"] = "test"
    rows.to_csv(path, index=False)
    assert cycle.assess(draft)[0] == "published"


def _labels(dataset: ManagedDataset) -> set[str]:
    return set(pd.read_csv(dataset.directory / "dataset.csv", dtype=str, keep_default_na=False).instance_label)


def _rename_used_class(cycle: Cycle, registry: _Registry) -> None:
    """Rename a class that has boxes and publish its boxes under the new name."""
    used = next(entry.api for entry in read_classes(cycle.parent.directory).classes if not entry.is_empty)
    assert used.name in _labels(cycle.parent)
    renamed = registry.rename(used.name)
    draft = cycle.update("used-class", fetched=set(), objects=[])
    entry = next(entry for entry in read_classes(draft.directory).classes if entry.api.number == used.number)
    assert (entry.api.name, entry.old_names, entry.is_empty) == (renamed, [used.name], False)
    assert renamed in _labels(draft)
    assert used.name not in _labels(draft)
    assert draft.verify().ready
    assert cycle.assess(draft)[0] == "published"
    assert renamed in _labels(cycle.parent)
    assert used.name not in _labels(cycle.parent)


def run_repeat_cycles(root: Path, fixture: Scenario, patch: pytest.MonkeyPatch) -> None:
    """Drive repeated public operations while checking remote version count and task inventory."""
    with _mutable_registry(root / "registry") as registry:
        patch.setenv("CLASS_API_URL", registry.url)
        reads = BodyReads()
        patch.setenv("CVETA2_DISABLE_CACHE", "true")
        cycle = _start(root, fixture, reads)
        reads.attach(patch)
        unchanged = cycle.update("unchanged", fetched=set(), objects=[])
        assert cycle.assess(unchanged)[0] == "unchanged"
        initial_rows = (cycle.parent.directory / "dataset.csv").read_bytes()
        _set_jobs(fixture.tasks[0], stage="validation", state="in progress")
        moved = cycle.update("job-only", fetched={fixture.tasks[0]}, objects=[])
        assert cycle.assess(moved)[0] == "published"
        assert (cycle.parent.directory / "dataset.csv").read_bytes() == initial_rows
        empty = [entry.api for entry in read_classes(cycle.parent.directory).classes if entry.is_empty]
        renamed = registry.rename(empty[0].name)
        changed = cycle.update("class-only", fetched=set(), objects=[])
        refreshed = read_classes(changed.directory).records
        assert next(row.name for row in refreshed if row.number == empty[0].number) == renamed
        reviewed = (changed.directory / "classes.yaml").read_bytes()
        # Publication uses the saved registry: a later live rename reaches no version until the next update.
        live_only = registry.rename(empty[1].name)
        assert cycle.assess(changed)[0] == "published"
        assert (cycle.parent.directory / "classes.yaml").read_bytes() == reviewed
        registry.rename(live_only, empty[1].name)
        assert (cycle.parent.directory / "dataset.csv").read_bytes() == initial_rows
        assert cycle.assess(cycle.update("no-second-change", fetched=set(), objects=[]))[0] == "unchanged"
        _rename_used_class(cycle, registry)
        _check_quarantines(cycle)


def test_managed_repeat_cycles(tmp_path: Path, scenario: Scenario, monkeypatch: pytest.MonkeyPatch) -> None:
    run_repeat_cycles(tmp_path, scenario, monkeypatch)
