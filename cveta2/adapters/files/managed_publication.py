"""Read current publication inputs and install a complete local review attempt."""

from __future__ import annotations

import json
import shutil
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import pandas as pd
import yaml

from cveta2.adapters.files.managed import payload_paths, read_managed, verify_version
from cveta2.adapters.files.managed_archives import read_managed_csv, read_payload_bytes
from cveta2.adapters.files.managed_checkout import expected_parent
from cveta2.adapters.files.managed_yaml import parse_metadata, parse_snapshot
from cveta2.adapters.files.verification import report_dict
from cveta2.application.ports.managed_progress import silent_phase
from cveta2.domain.managed.metadata import ManagedDatasetError
from cveta2.domain.managed.publication import ManagedPublicationPreview, PublicationDraft, PublicationParent
from cveta2.domain.managed.review import ReviewRows, build_review_rows
from cveta2.domain.managed.verification import legacy_winner_findings
from cveta2.domain.models import CSV_COLUMNS
from cveta2.domain.output import CSV_WRITE_OPTIONS

if TYPE_CHECKING:
    from cveta2.application.ports.managed_progress import CountedPhase, Phase
    from cveta2.domain.managed.publication import PublicationAttempt

_REPORT = "report.json"
_ERRORS = "errors.csv"
_PREVIEW = "preview"
_MARKER = ".cveta2-review"
_REVIEW_ENTRIES = frozenset({_REPORT, _ERRORS, _PREVIEW, _MARKER})


def read_publication_draft(directory: Path, *, phase: Phase = nullcontext) -> PublicationDraft:
    """Capture the editable rows and their exact expected parent once."""
    payload = read_managed(directory, phase=phase)
    with phase("Проверка состава и родительской версии"):
        names = payload_paths(payload.snapshot)
        parent = expected_parent(directory, payload.snapshot)
    return PublicationDraft(payload.definition, payload.snapshot, payload.annotations, parent, names)


def read_publication_parent(metadata: Path, annotations: Path) -> PublicationParent:
    """Read the exact downloaded parent's frozen definition and CSV."""
    try:
        definition = parse_metadata(metadata.read_bytes(), name=str(metadata))
        rows = read_managed_csv(annotations.read_bytes(), source=str(annotations))
    except OSError as error:
        raise ManagedDatasetError(f"Cannot read managed parent ({type(error).__name__}).") from error
    if definition.classes is None:
        raise ManagedDatasetError("Managed parent has no frozen class map.")
    return PublicationParent(definition, rows)


def _stage_payload(directory: Path, preview: Path, attempt: PublicationAttempt, phase: CountedPhase) -> tuple[str, ...]:
    if attempt.draft is None or attempt.snapshot is None or attempt.definition is None or attempt.validation is None:
        return ("No verified publication payload is available.",)
    preview.mkdir()
    attempt.validation.clean.to_csv(preview / "dataset.csv", **CSV_WRITE_OPTIONS)
    definition = attempt.definition.model_dump(mode="json", exclude_none=True)
    (preview / "dataset.yaml").write_text(
        yaml.safe_dump(definition, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    try:
        for name in attempt.draft.payload_names:
            if name in {"dataset.csv", "dataset.yaml"}:
                continue
            with phase(f"Подготовка {name}"):
                target = preview / name
                target.parent.mkdir(parents=True, exist_ok=True)
                content = read_payload_bytes(directory, name)
                if name == "tasks.yaml":
                    snapshot = parse_snapshot(content)
                    if snapshot != attempt.draft.snapshot:
                        return ("tasks.yaml changed during preview. Run the verification again.",)
                    if snapshot.has_image_history:
                        issues = legacy_winner_findings(attempt.validation.clean, snapshot)
                        if issues:
                            return tuple(issue.message for issue in issues)
                    inventory = attempt.snapshot.model_dump(mode="json", exclude_unset=True)
                    content = yaml.safe_dump(inventory, sort_keys=False, allow_unicode=True).encode()
                target.write_bytes(content)
    except ManagedDatasetError as error:
        return (str(error),)
    result = verify_version(preview, phase=phase)
    if not result.ready:
        return (*result.blockers, *(issue.message for issue in result.findings if issue.severity == "error"))
    return ()


def _review_rows(attempt: PublicationAttempt) -> ReviewRows:
    if (
        attempt.draft is None
        or attempt.validation is None
        or attempt.media is None
        or attempt.validation.structural_errors
    ):
        return ReviewRows(pd.DataFrame(columns=CSV_COLUMNS))
    return build_review_rows(attempt.draft.annotations, attempt.validation, attempt.media)


def _write_diagnostics(stage: Path, attempt: PublicationAttempt, blockers: tuple[str, ...], phase: Phase) -> None:
    with phase("Экспорт errors.csv для проверки в CVAT"):
        review = _review_rows(attempt)
        review.rows.to_csv(stage / _ERRORS, **CSV_WRITE_OPTIONS)
    report = report_dict(attempt.validation) if attempt.validation is not None else {}
    definition = attempt.draft.definition if attempt.draft else None
    report.update(
        ready=not blockers,
        blockers=list(blockers),
        destination=definition.clearml.model_dump(exclude_none=True) if definition else None,
        expected_parent=attempt.draft.expected_parent if attempt.draft else None,
        changes=asdict(attempt.changes),
        unplaced_review_findings=[asdict(finding) for finding in review.unplaced],
    )
    (stage / _REPORT).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _check_destination(directory: Path) -> None:
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise ManagedDatasetError(f"Review output {directory} must be a regular directory.")
    if not directory.exists():
        return
    entries = {path.name for path in directory.iterdir()}
    if entries and (_MARKER not in entries or entries - _REVIEW_ENTRIES):
        raise ManagedDatasetError(f"Review output {directory} contains unrelated files. Choose a different --output.")


def _install_review(stage: Path, output: Path, backup: Path) -> None:
    _check_destination(output)
    if output.exists():
        output.rename(backup)
    try:
        stage.rename(output)
    except OSError:
        if backup.exists() and not output.exists():
            backup.rename(output)
        raise


def write_publication_preview(
    directory: Path, output: Path | None, attempt: PublicationAttempt, *, phase: CountedPhase = silent_phase
) -> ManagedPublicationPreview:
    """Persist current diagnostics and, when ready, the exact managed payload."""
    with phase("Запись результатов проверки публикации"):
        destination = output or directory.with_name(f"{directory.name}-review")
        try:
            destination = destination.expanduser().absolute()
            if directory.is_relative_to(destination.resolve()):
                raise ManagedDatasetError("Review output must be separate from the editable draft.")
            _check_destination(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".cveta2-review-", dir=destination.parent) as holder:
                stage = Path(holder) / "attempt"
                stage.mkdir()
                blockers = attempt.blockers
                if not blockers:
                    preview = stage / _PREVIEW
                    blockers = _stage_payload(directory, preview, attempt, phase)
                    if blockers:
                        shutil.rmtree(preview, ignore_errors=True)
                _write_diagnostics(stage, attempt, blockers, phase)
                (stage / _MARKER).touch()
                _install_review(stage, destination, Path(holder) / "previous")
        except OSError as error:
            raise ManagedDatasetError(f"Cannot write review {destination} ({type(error).__name__}).") from error
    draft = attempt.draft
    return ManagedPublicationPreview(
        report_path=destination / _REPORT,
        errors_csv=destination / _ERRORS,
        preview_directory=None if blockers else destination / _PREVIEW,
        destination=draft.definition.clearml if draft else None,
        expected_parent=draft.expected_parent if draft else None,
        payload_names=draft.payload_names if draft else (),
        changes=attempt.changes,
        blockers=blockers,
        validation=attempt.validation,
    )
