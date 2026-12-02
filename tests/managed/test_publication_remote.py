"""Exercise exact managed ClearML publication and known-child recovery."""

import hashlib
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cveta2.adapters.clearml.bundle import ClearMLStore, ManagedPublishRequest
from cveta2.adapters.execution.progress import ProgressEvent, observe_progress, phase
from cveta2.domain.bundle.models import UploadError
from cveta2.domain.configuration.models import ClearMLDestination

_NAMES = (
    "dataset.yaml",
    "snapshot.yaml",
    "tasks.csv",
    "classes.yaml",
    "dataset.csv",
    "extended/obsolete.csv.tar.gz",
    "extended/in_progress.csv.tar.gz",
    "extended/deleted.csv.tar.gz",
    "extended/.tasks/task_42.csv.tar.gz",
)


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    payload = tmp_path / "payload"
    manifest = {}
    for name in _NAMES:
        target = payload / name
        target.parent.mkdir(parents=True, exist_ok=True)
        content = name.encode()
        target.write_bytes(content)
        manifest[name] = hashlib.sha256(content).hexdigest()
    parent = Mock(id="parent", project="Quality/Steel", name="defects")
    parent.name = "defects"
    parent.is_final.return_value = True
    child = Mock(id="child", project="Quality/Steel", version="1.1.0")
    child.name = "defects"
    child.is_final.return_value = False
    child.is_dirty.return_value = False
    child.get_dependency_graph.return_value = {"child": ["parent"], "parent": []}
    child.get_local_copy.return_value = str(payload)
    files = ["old.csv", "external.jpg"]
    child.list_files.side_effect = lambda: list(files)
    child.remove_files.side_effect = lambda **_kwargs: files.clear()
    child.add_files.side_effect = lambda *, path, local_base_folder: files.append(
        Path(path).relative_to(local_base_folder).as_posix()
    )

    def finalize(**_kwargs: object) -> bool:
        child.is_final.return_value = True
        return True

    child.finalize.side_effect = finalize
    sdk = Mock()
    sdk.list_datasets.return_value = [{"project": "Quality/Steel", "name": "defects", "id": "parent"}]
    sdk.get.side_effect = lambda **args: child if args.get("dataset_id") == "child" else parent
    sdk.create.return_value = child
    monkeypatch.setitem(sys.modules, "clearml", SimpleNamespace(Dataset=sdk))
    return SimpleNamespace(
        payload=payload, manifest=manifest, parent=parent, child=child, sdk=sdk, files=files, finalize=finalize
    )


def _request(remote: SimpleNamespace, *, output_uri: str | None = None) -> ManagedPublishRequest:
    return ManagedPublishRequest(
        ClearMLDestination(project="Quality/Steel", dataset="defects", output_uri=output_uri),
        "parent",
        remote.payload,
        remote.manifest,
    )


@pytest.mark.parametrize("uri", [None, "s3://datasets/steel"])
def test_managed_publish_replaces_inherited_files_and_reads_back_exact_child(
    remote: SimpleNamespace, uri: str | None
) -> None:
    states: list[str | None] = []
    result = ClearMLStore().publish_managed(_request(remote, output_uri=uri), record_pending=states.append)

    assert result.dataset_id == "child"
    assert states == [None, "child"]
    kwargs = remote.sdk.create.call_args.kwargs
    assert kwargs["parent_datasets"] == ["parent"]
    assert kwargs.get("output_uri") == uri
    assert ("output_uri" in kwargs) == (uri is not None)
    assert set(remote.files) == set(_NAMES)
    assert remote.sdk.get.call_args.kwargs == {"dataset_id": "child"}
    remote.parent.remove_files.assert_not_called()
    remote.parent.add_files.assert_not_called()


def test_managed_publish_declines_stale_parent_before_recording_create_intent(remote: SimpleNamespace) -> None:
    remote.parent.id = "another-child"
    states: list[str | None] = []
    with pytest.raises(UploadError, match="parent"):
        ClearMLStore().publish_managed(_request(remote), record_pending=states.append)
    assert states == []
    remote.sdk.create.assert_not_called()


def test_lost_finalize_response_reconciles_matching_bytes_without_second_create(remote: SimpleNamespace) -> None:
    def finalize_then_lose_response(**kwargs: object) -> bool:
        remote.finalize(**kwargs)
        raise OSError("read timeout")

    remote.child.finalize.side_effect = finalize_then_lose_response
    states: list[str | None] = []
    store = ClearMLStore()
    request = _request(remote)
    with pytest.raises(UploadError, match="child"):
        store.publish_managed(request, record_pending=states.append)
    assert states == [None, "child"]

    pending = replace(request, child_id="child")
    publication = store.reconcile_managed(pending)
    assert publication is not None
    assert publication.dataset_id == "child"
    remote.sdk.create.assert_called_once()
    remote.child.finalize.assert_called_once()
    remote.child.get_local_copy.assert_called()

    (remote.payload / "dataset.csv").write_bytes(b"corrupt")
    with pytest.raises(UploadError, match=r"dataset\.csv"):
        store.reconcile_managed(pending)
    remote.sdk.create.assert_called_once()


def test_pending_unfinalized_child_resumes_by_id_under_visible_upload_phase(remote: SimpleNamespace) -> None:
    seen = threading.Event()
    events: list[ProgressEvent] = []

    def observe(event: ProgressEvent) -> None:
        events.append(event)
        if "child" in event.stage and event.status == "waiting" and event.elapsed > 0:
            seen.set()

    def wait_upload(**_kwargs: object) -> bool:
        assert seen.wait(3)
        return True

    remote.child.upload.side_effect = wait_upload
    store = ClearMLStore()
    request = replace(_request(remote), child_id="child")
    assert store.reconcile_managed(request) is None
    states: list[str | None] = []
    with observe_progress(observe, interval=0.01):
        assert store.publish_managed(request, record_pending=states.append, phase=phase).dataset_id == "child"
    assert states == []
    remote.sdk.create.assert_not_called()
    assert events[-1].status == "finished"


def test_pending_id_with_wrong_parent_cannot_be_resumed(remote: SimpleNamespace) -> None:
    remote.child.get_dependency_graph.return_value = {"child": ["unrelated"]}
    with pytest.raises(UploadError, match="parent"):
        ClearMLStore().reconcile_managed(replace(_request(remote), child_id="child"))
    remote.child.remove_files.assert_not_called()
    remote.sdk.create.assert_not_called()


def test_reconciliation_checks_returned_child_identity_and_destination(remote: SimpleNamespace) -> None:
    store = ClearMLStore()
    request = replace(_request(remote), child_id="child")
    remote.child.id = "different"
    with pytest.raises(UploadError, match="expected child child"):
        store.reconcile_managed(request)
    remote.child.id = "child"
    remote.child.project = "Other/Steel"
    with pytest.raises(UploadError, match="different project or dataset"):
        store.reconcile_managed(request)
    remote.child.remove_files.assert_not_called()


def test_reconciliation_declines_duplicate_manifest_entries(remote: SimpleNamespace) -> None:
    remote.child.is_final.return_value = True
    remote.child.list_files.side_effect = lambda: [*_NAMES, "dataset.csv"]
    with pytest.raises(UploadError, match="unexpected finalized file manifest"):
        ClearMLStore().reconcile_managed(replace(_request(remote), child_id="child"))
    remote.child.get_local_copy.assert_not_called()


def test_incomplete_managed_partitions_decline_before_creation(remote: SimpleNamespace) -> None:
    missing = dict(remote.manifest)
    del missing["extended/deleted.csv.tar.gz"]
    with pytest.raises(UploadError, match="missing a required root file or partition archive"):
        ClearMLStore().publish_managed(replace(_request(remote), manifest=missing), record_pending=Mock())
    remote.sdk.create.assert_not_called()
