"""Exercise current-draft publication and recovery through the managed facade."""

from __future__ import annotations

import hashlib
import json
import sys
from typing import TYPE_CHECKING

import pytest

from cveta2 import Cveta2Error, ManagedDataset
from cveta2.adapters.clearml.bundle import ClearMLStore
from cveta2.adapters.files.managed_archives import PARTITION_ARCHIVES
from cveta2.domain.bundle.models import Publication, UploadError
from cveta2.domain.managed.publication import ManagedPublicationError
from cveta2.interfaces.cli import main
from tests.managed.layout import ROOT_FILES
from tests.managed.test_verification import make_publication_draft

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cveta2.adapters.clearml.bundle import ManagedPublishRequest
    from cveta2.application.ports.managed_progress import Phase

_PENDING = ".cveta2/publication-pending.json"


def test_publish_reruns_current_draft_checks_and_keeps_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, calls = make_publication_draft(tmp_path, monkeypatch)
    dataset = ManagedDataset.open(directory)
    preview = dataset.verify(for_publish=True)
    assert preview.ready
    original = directory / "dataset.csv"
    original.write_text(original.read_text(encoding="utf-8").replace(",val\n", ",\n"), encoding="utf-8")
    edited = original.read_bytes()

    with pytest.raises(ManagedPublicationError, match=r"val\.jpg") as error:
        dataset.publish()

    assert error.value.result is not None
    assert error.value.result.errors_csv == directory / "errors.csv"
    assert len(calls) == 2
    assert original.read_bytes() == edited
    assert (directory / "errors.csv").is_file()
    report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    assert not report["ready"]
    assert report["changes"]["missing_split_images"] == ["val.jpg"]


def test_publish_uses_current_storage_and_exact_fresh_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory, calls = make_publication_draft(tmp_path, monkeypatch)
    dataset = ManagedDataset.open(directory)
    assert dataset.verify(for_publish=True).ready
    yaml = directory / "dataset.yaml"
    yaml.write_text(
        yaml.read_text(encoding="utf-8").replace("s3://bucket/versions", "s3://new/versions"), encoding="utf-8"
    )
    sent: list[ManagedPublishRequest] = []

    def publish(
        _store: ClearMLStore,
        request: ManagedPublishRequest,
        *,
        record_pending: Callable[[str | None], None],
        phase: Phase,
    ) -> Publication:
        del phase
        sent.append(request)
        assert request.destination.output_uri == "s3://new/versions"
        assert request.expected_parent is None
        assert not request.directory.is_relative_to(directory.with_name(f"{directory.name}-review"))
        names = {
            path.relative_to(request.directory).as_posix() for path in request.directory.rglob("*") if path.is_file()
        }
        assert names == {*ROOT_FILES, *PARTITION_ARCHIVES}
        assert request.manifest == {
            name: hashlib.sha256((request.directory / name).read_bytes()).hexdigest() for name in names
        }
        for name in PARTITION_ARCHIVES:
            assert (request.directory / name).read_bytes() == (directory / name).read_bytes()
        record_pending(None)
        record_pending("created")
        return Publication("created", "1.0.0")

    monkeypatch.setattr(ClearMLStore, "publish_managed", publish)
    main(["dataset", "publish", str(directory)])

    assert len(calls) == 2
    assert len(sent) == 1
    captured = capsys.readouterr()
    assert "Проверка архивов" in captured.out
    assert "created" in captured.out
    assert (directory / "errors.csv").is_file()
    assert not (directory / _PENDING).exists()
    result = json.loads((directory / "publication.json").read_text(encoding="utf-8"))
    assert result["dataset_id"] == "created"


def test_lost_finalize_response_reconciles_pending_receipt_without_creating_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory, calls = make_publication_draft(tmp_path, monkeypatch)
    sent: list[ManagedPublishRequest] = []
    reconciled: list[ManagedPublishRequest] = []

    def publish(
        _store: ClearMLStore,
        request: ManagedPublishRequest,
        *,
        record_pending: Callable[[str | None], None],
        phase: Phase,
    ) -> Publication:
        del phase
        sent.append(request)
        sys.stdout.write("ClearML SDK upload progress\n")
        record_pending(None)
        intent = json.loads((directory / _PENDING).read_text(encoding="utf-8"))
        assert intent["child_id"] is None
        assert intent["manifest"] == request.manifest
        record_pending("already-finalized")
        raise UploadError("Lost response from ClearML child already-finalized")

    def reconcile(_store: ClearMLStore, request: ManagedPublishRequest, *, phase: Phase) -> Publication:
        del phase
        reconciled.append(request)
        sys.stdout.write("ClearML SDK child lookup\n")
        assert request.child_id == "already-finalized"
        assert request.manifest == sent[0].manifest
        return Publication("already-finalized", "1.0.0")

    monkeypatch.setattr(ClearMLStore, "publish_managed", publish)
    monkeypatch.setattr(ClearMLStore, "reconcile_managed", reconcile)
    with pytest.raises(ManagedPublicationError, match="already-finalized"):
        ManagedDataset.open(directory).publish()

    saved = json.loads((directory / _PENDING).read_text(encoding="utf-8"))
    assert saved["child_id"] == "already-finalized"
    report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    assert "already-finalized" in report["publication_failure"]

    result = ManagedDataset.open(directory).publish()

    assert result.dataset_id == "already-finalized"
    assert len(sent) == 1
    assert len(reconciled) == 1
    assert len(calls) == 1
    assert not (directory / _PENDING).exists()
    report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    assert "publication_failure" not in report
    assert report["publication"]["dataset_id"] == "already-finalized"
    sys.stdout.write("caller output\n")
    captured = capsys.readouterr()
    assert captured.out == "caller output\n"
    assert "ClearML SDK upload progress" in captured.err
    assert "ClearML SDK child lookup" in captured.err
    assert "Публикация управляемого датасета · started" in captured.err


def test_unknown_create_outcome_keeps_receipt_and_blocks_another_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, calls = make_publication_draft(tmp_path, monkeypatch)
    sent: list[ManagedPublishRequest] = []

    def unknown(
        _store: ClearMLStore,
        request: ManagedPublishRequest,
        *,
        record_pending: Callable[[str | None], None],
        phase: Phase,
    ) -> Publication:
        del phase
        sent.append(request)
        record_pending(None)
        raise UploadError("ClearML create response was lost")

    monkeypatch.setattr(ClearMLStore, "publish_managed", unknown)
    with pytest.raises(Cveta2Error, match="response was lost"):
        ManagedDataset.open(directory).publish()

    pending = (directory / _PENDING).read_bytes()
    with pytest.raises(Cveta2Error, match="unknown outcome"):
        ManagedDataset.open(directory).publish()

    assert (directory / _PENDING).read_bytes() == pending
    assert len(sent) == 1
    assert len(calls) == 1


def test_pending_unfinalized_child_requires_the_same_current_verified_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, calls = make_publication_draft(tmp_path, monkeypatch)
    ids: list[str | None] = []

    def upload(
        _store: ClearMLStore,
        request: ManagedPublishRequest,
        *,
        record_pending: Callable[[str | None], None],
        phase: Phase,
    ) -> Publication:
        del phase
        ids.append(request.child_id)
        if request.child_id is None:
            record_pending(None)
            record_pending("unfinished")
            raise UploadError("ClearML upload halted for unfinished")
        return Publication(request.child_id, "1.0.0")

    def reconcile(_store: ClearMLStore, request: ManagedPublishRequest, *, phase: Phase) -> None:
        del phase
        assert request.child_id == "unfinished"

    monkeypatch.setattr(ClearMLStore, "publish_managed", upload)
    monkeypatch.setattr(ClearMLStore, "reconcile_managed", reconcile)
    dataset = ManagedDataset.open(directory)
    with pytest.raises(Cveta2Error, match="halted"):
        dataset.publish()

    metadata = directory / "dataset.yaml"
    original = metadata.read_text(encoding="utf-8")
    metadata.write_text(original.replace("s3://bucket/versions", "s3://other/versions"), encoding="utf-8")
    with pytest.raises(Cveta2Error, match="differs from the verified payload"):
        dataset.publish()
    assert ids == [None]

    metadata.write_text(original, encoding="utf-8")
    result = dataset.publish()

    assert result.dataset_id == "unfinished"
    assert ids == [None, "unfinished"]
    assert len(calls) == 3
