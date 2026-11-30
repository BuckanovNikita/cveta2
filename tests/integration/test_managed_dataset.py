"""Owned live CVAT + MinIO CSV + ClearML managed publication and reuse."""

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

import boto3
import pandas as pd
import pytest
import yaml
from PIL import Image

from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.adapters.cvat.sdk_adapter import SdkCvatApiAdapter
from cveta2.adapters.files.managed_sources import LocalSourceFiles
from cveta2.application.ports.dtos import RawAnnotations, RawJob
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.preparation import ManagedRecord
from cveta2.domain.models import ProjectInfo
from cveta2.interfaces import managed_datasets as api
from tests.integration.clearml_run import RunSettings, project_name
from tests.integration.conftest import (
    _make_sdk_client,
    find_seeded_project,
    make_integration_config,
)

pytest_plugins = ("tests.integration.test_clearml",)


class ConfigPaths(TypedDict):
    config_path: Path
    project_config: Path


@pytest.fixture
def reviewed_seed_project(clearml_run: RunSettings) -> Iterator[ProjectInfo]:
    """Review two exact-owned tasks and restore every original job on teardown."""
    sdk = _make_sdk_client()
    adapter = SdkCvatApiAdapter(sdk)
    restore_jobs: list[RawJob] = []
    try:
        project = find_seeded_project(adapter)
        assert project.name.split(maxsplit=1)[0] == clearml_run.tag
        assert adapter.get_project(project.id) == project
        tasks = adapter.get_project_tasks(project.id)
        assert len(tasks) >= 2, "the owned seeded project must contain two tasks"
        assert all(task.project_id == project.id for task in tasks)
        for selected in sorted(tasks, key=lambda task: task.id, reverse=True)[:2]:
            assert adapter.get_task(selected.id).project_id == project.id
            jobs = adapter.get_task_jobs(selected.id)
            assert jobs, "the selected owned task must contain jobs"
            assert all(job.stage and job.state for job in jobs)
            # Record originals before each task's first possibly partial write.
            # A second reviewed task proves reuse independently of issue writes.
            restore_jobs.extend(jobs)
            for job in jobs:
                adapter.update_job(job.id, stage="acceptance", state="completed")
            assert adapter.get_task(selected.id).status == "completed"
        yield project
    finally:
        errors = []
        try:
            for job in reversed(restore_jobs):
                try:
                    adapter.update_job(job.id, stage=job.stage, state=job.state)
                except Cveta2Error as error:
                    errors.append(f"job {job.id}: {error}")
        finally:
            sdk.close()
        if errors:
            pytest.fail("Could not restore owned CVAT jobs: " + "; ".join(errors))


def test_live_mixed_sources_publish_exact_payload_and_reuse_completed_tasks(  # noqa: PLR0915 - one owned full-lifecycle scenario.
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clearml_run: RunSettings,
    class_api: str,
    reviewed_seed_project: ProjectInfo,
) -> None:
    """Use only the seeded tagged project/bucket and exact-owned ClearML names."""
    from clearml import Dataset

    for target, source in (
        ("AWS_ENDPOINT_URL_S3", "MINIO_ENDPOINT"),
        ("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY"),
        ("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY"),
        ("AWS_DEFAULT_REGION", "MINIO_REGION"),
    ):
        monkeypatch.setenv(target, os.environ[source])
    bucket = os.environ["MINIO_BUCKET"]
    assert bucket == clearml_run.tag
    cfg = make_integration_config()
    project = reviewed_seed_project

    images = tmp_path / "images"
    images.mkdir()
    external_rows = []
    for index in range(16):
        name = f"managed-external-{index}.png"
        color = tuple(hashlib.sha256(name.encode()).digest()[:3])
        Image.new("RGB", (32, 32), color).save(images / name)
        external_rows.append(
            {
                "image_name": name,
                "image_path": str(images / name),
                "instance_label": "cat",
                "bbox_x_tl": 1,
                "bbox_y_tl": 1,
                "bbox_x_br": 20,
                "bbox_y_br": 20,
            }
        )
    object_key = f"managed-source/{uuid4().hex}.csv"
    s3 = boto3.client("s3", endpoint_url=os.environ["MINIO_ENDPOINT"])
    s3.put_object(
        Bucket=bucket,
        Key=object_key,
        Body=pd.DataFrame(external_rows).to_csv(index=False).encode(),
    )
    try:
        shared = tmp_path / "project-config.yaml"
        shared.write_text(
            yaml.safe_dump(
                {
                    "schema_version": 1,
                    "cvat": {"host": cfg.host, "organization": cfg.organization},
                    "projects": {"seeded": {"id": project.id, "name": project.name}},
                    "datasets": {
                        "combined": {
                            "sources": [
                                {"name": "cvat", "type": "cvat", "project": "seeded"},
                                {
                                    "name": "supplemental",
                                    "type": "s3-csv",
                                    "uri": f"s3://{bucket}/{object_key}",
                                },
                            ],
                            "clearml": {
                                "project": project_name(clearml_run.tag, "managed-dataset"),
                                "dataset": f"{clearml_run.tag}-{uuid4().hex[:8]}",
                            },
                            "api_url": class_api,
                            "s3_roots": [f"s3://{bucket}"],
                        }
                    },
                }
            )
        )
        personal = tmp_path / "personal.yaml"
        personal.write_text(
            yaml.safe_dump(
                {
                    "schema_version": 1,
                    "global_config": str(shared),
                    "cvat": {"username": cfg.username, "password": cfg.password},
                    "cache": {"images_root": str(images)},
                }
            )
        )
        options: ConfigPaths = {"config_path": personal, "project_config": shared}
        # The cold-start SDK warning and the JSON result must survive real shell piping.
        versions = subprocess.run(  # noqa: S603 - fixed CLI and run-owned files
            [sys.executable, "-m", "cveta2", "dataset", "versions", "combined", "--config", str(personal), "--json"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        assert json.loads(versions.stdout) == []
        assert "No projects were found" in versions.stderr
        shared_bytes = shared.read_bytes()
        fetched = tmp_path / "fetched"
        api.fetch_dataset("combined", output_dir=fetched, **options)
        snapshot = LocalSourceFiles().read_snapshot(fetched)
        assert snapshot.parent_id is None, "configured sources must support cold start"
        expected_registry = HttpClassApi().fetch(class_api)
        assert snapshot.registry == expected_registry
        sdk = _make_sdk_client()
        try:
            expected_labels = SdkCvatApiAdapter(sdk).get_project_labels(project.id)
        finally:
            sdk.close()
        assert next(source for source in snapshot.sources if source.type == "cvat").labels == expected_labels
        frame = pd.read_csv(fetched / "dataset.csv", keep_default_na=False)
        assert set(frame["source_id"]) == {"cvat", "supplemental"}
        # An opaque external transform may choose one annotation per image and
        # normalize classes/coordinates; it retains explicit source lineage.
        transformed = frame.drop_duplicates("image_name").copy()
        for name in transformed["image_name"]:
            color = tuple(hashlib.sha256(str(name).encode()).digest()[:3])
            Image.new("RGB", (32, 32), color).save(images / str(name))
        transformed["image_path"] = transformed["image_name"].map(lambda name: str(images / str(name)))
        transformed["instance_label"] = "cat"
        transformed["instance_shape"] = "box"
        transformed["image_width"] = 32
        transformed["image_height"] = 32
        for column, value in (
            ("bbox_x_tl", 1),
            ("bbox_y_tl", 1),
            ("bbox_x_br", 20),
            ("bbox_y_br", 20),
        ):
            transformed[column] = value
        cvat_rows = transformed.loc[transformed["source_id"].eq("cvat")]
        assert not cvat_rows.empty
        bad_position = cvat_rows.index[0]
        bad_image = str(transformed.loc[bad_position, "image_name"])
        bad_task = int(transformed.loc[bad_position, "source_task_id"])
        bad_frame = int(transformed.loc[bad_position, "source_frame_id"])
        transformed.loc[bad_position, "bbox_x_br"] = 1
        # Splits are set by hand; the val image is not the broken one cleanup drops.
        transformed["split"] = "train"
        transformed.loc[transformed.index.drop(bad_position)[0], "split"] = "val"
        transformed_path = tmp_path / "transformed.csv"
        transformed.to_csv(transformed_path, index=False)
        prepared = tmp_path / "prepared"
        summary = api.prepare_managed_dataset(
            "combined",
            transformed_path,
            source=fetched,
            output_dir=prepared,
            clean=True,
            **options,
        )
        assert summary.ready, summary.report
        written = json.loads((prepared / "preparation.json").read_bytes())
        assert (written["parent_id"], written["format_version"]) == (None, 3)
        assert not (prepared / "preparation.sha256").exists()
        record = ManagedRecord.model_validate_json((prepared / "preparation.json").read_bytes())
        finding = next(
            finding for finding in record.findings if finding.task_id == bad_task and finding.frame_id == bad_frame
        )
        sibling = tmp_path / "sibling-preparation"
        sibling_summary = api.prepare_managed_dataset(
            "combined",
            transformed_path,
            source=fetched,
            output_dir=sibling,
            clean=True,
            **options,
        )
        assert sibling_summary.ready, sibling_summary.report
        first_feedback = api.report_dataset_errors(prepared, **options)
        assert first_feedback.created >= 1
        assert first_feedback.failed == []
        assert first_feedback.unmapped == 0
        repeated_feedback = api.report_dataset_errors(prepared, **options)
        assert repeated_feedback.created == 0
        assert repeated_feedback.existing >= 1
        assert repeated_feedback.failed == []
        assert repeated_feedback.unmapped == 0
        sdk = _make_sdk_client()
        try:
            adapter = SdkCvatApiAdapter(sdk)
            marker = f"[{finding.marker}]"
            assert any(
                issue.frame == bad_frame and any(marker in comment for comment in issue.comments)
                for issue in adapter.get_task_issues(bad_task)
            )
            current_tasks = {task.id: task for task in adapter.get_project_tasks(project.id)}
        finally:
            sdk.close()
        # A sibling prepared before the issue writes shares acknowledged feedback
        # history and must not mistake those writes for external annotation edits.
        # Publication rebuilds the derived bookkeeping, so hand-blanked assignments come back.
        sibling_metadata = yaml.safe_load((sibling / "dataset.yaml").read_text())
        sibling_metadata["managed"]["assignments"] = {}
        (sibling / "dataset.yaml").write_text(yaml.safe_dump(sibling_metadata))
        publication = api.publish_dataset(sibling, **options)
        remote = Dataset.get(dataset_id=publication.dataset_id)
        assert remote.is_final()
        assert set(remote.list_files()) == {"dataset.csv", "dataset.yaml", "tasks.yaml"}
        local = Path(remote.get_local_copy(use_soft_links=False))
        metadata = yaml.safe_load((local / "dataset.yaml").read_bytes())
        assert metadata["schema_version"] == 1
        assert metadata["managed"]["assignments"]
        assert (local / "tasks.yaml").read_bytes() == (sibling / "tasks.yaml").read_bytes()
        published_snapshot = LocalSourceFiles().read_snapshot(local / "tasks.yaml")
        assert published_snapshot.registry == expected_registry
        assert next(source for source in published_snapshot.sources if source.type == "cvat").labels == expected_labels
        assert {item.type for item in LocalSourceFiles().read_snapshot(local / "tasks.yaml").sources} == {
            "cvat",
            "s3-csv",
        }
        clean_rows = pd.read_csv(local / "dataset.csv", keep_default_na=False)
        assert len(clean_rows) == len(transformed) - 1
        assert bad_image not in set(clean_rows["image_name"])
        completed_ids = {task.id for item in snapshot.sources for task in item.tasks.values() if task.completed}
        assert len(completed_ids) >= 2
        # Issue writes may advance one task's timestamp. Its reviewed snapshot
        # may conservatively trigger one refetch; unchanged tasks must be reused.
        unchanged_completed_ids = {
            task.id
            for item in snapshot.sources
            for task in item.tasks.values()
            if task.completed and current_tasks[task.id].updated_date == task.updated_date
        }
        assert unchanged_completed_ids - {bad_task}
        annotation_reads: list[int] = []
        original = SdkCvatApiAdapter.get_task_annotations

        def tracked_read(self: SdkCvatApiAdapter, task_id: int) -> RawAnnotations:
            annotation_reads.append(task_id)
            return original(self, task_id)

        monkeypatch.setattr(SdkCvatApiAdapter, "get_task_annotations", tracked_read)
        api.fetch_dataset("combined", output_dir=tmp_path / "again", **options)
        assert unchanged_completed_ids.isdisjoint(annotation_reads)
        assert shared.read_bytes() == shared_bytes
    finally:
        # This exact object belongs to this case in the already owned run bucket.
        s3.delete_object(Bucket=bucket, Key=object_key)
        s3.close()


@pytest.fixture(scope="module")
def packaged_cveta2(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Install the built wheel separately and reuse the locked test dependencies."""
    root = Path(__file__).resolve().parents[2]
    scratch = tmp_path_factory.mktemp("packaged-cveta2")
    subprocess.run(  # noqa: S603 - build the checkout under test
        ["uv", "build", "--wheel", "--out-dir", str(scratch)],  # noqa: S607
        cwd=root,
        check=True,
        timeout=120,
    )
    (wheel,) = scratch.glob("cveta2-*.whl")
    installed = scratch / "installed"
    subprocess.run(  # noqa: S603 - install the wheel under test
        ["uv", "pip", "install", "--python", sys.executable, "--target", str(installed), "--no-deps", str(wheel)],  # noqa: S607
        cwd=scratch,
        check=True,
        timeout=60,
    )
    return installed / "bin" / "cveta2", installed


def _run_packaged_fetch(packaged: tuple[Path, Path], personal: Path, output: Path) -> subprocess.CompletedProcess[str]:
    executable, installed = packaged
    env = dict(os.environ, PYTHONPATH=str(installed))
    env.pop("CVETA2_GLOBAL_CONFIG", None)
    env.pop("CVETA2_CONFIG", None)
    for target, source in (
        ("AWS_ENDPOINT_URL_S3", "MINIO_ENDPOINT"),
        ("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY"),
        ("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY"),
        ("AWS_DEFAULT_REGION", "MINIO_REGION"),
    ):
        env[target] = os.environ[source]
    return subprocess.run(  # noqa: S603 - installed entry point and run-owned files
        [
            str(executable),
            "dataset",
            "fetch",
            "managed",
            "--config",
            str(personal),
            "--output-dir",
            str(output),
            "--json",
        ],
        cwd=personal.parent,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


@pytest.mark.parametrize("scenario", ["normal", "ignored-tasks", "invalid-source"])
def test_live_packaged_dataset_fetch(  # noqa: PLR0913, PLR0915, PLR0917 - one shared live CLI setup and its outcome assertions.
    scenario: str,
    tmp_path: Path,
    packaged_cveta2: tuple[Path, Path],
    clearml_run: RunSettings,
    class_api: str,
    reviewed_seed_project: ProjectInfo,
) -> None:
    project = reviewed_seed_project
    with _make_sdk_client() as sdk:
        tasks = {task.name: task.id for task in SdkCvatApiAdapter(sdk).get_project_tasks(project.id)}
    expected_ids = set(tasks.values())
    ignore = []
    visible, silent = tasks["normal"], tasks["all-empty"]
    if scenario == "ignored-tasks":
        ignore = [{"id": visible}, {"id": silent, "silent": True}]
        expected_ids -= {visible, silent}

    sources = [{"name": "seed", "type": "cvat", "project": "seeded"}]
    missing_uri = f"s3://{os.environ['MINIO_BUCKET']}/missing/{uuid4().hex}.csv"
    if scenario == "invalid-source":
        sources.append({"name": "missing", "type": "s3-csv", "uri": missing_uri})
    cfg = make_integration_config()
    shared = tmp_path / "project-config.yaml"
    shared.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "cvat": {"host": cfg.host, "organization": cfg.organization},
                "projects": {"seeded": {"id": project.id, "name": project.name, "ignore": ignore}},
                "datasets": {
                    "managed": {
                        "sources": sources,
                        "clearml": {
                            "project": project_name(clearml_run.tag, "packaged-fetch"),
                            "dataset": f"{clearml_run.tag}-{uuid4().hex[:8]}",
                        },
                        "api_url": class_api,
                    }
                },
            }
        )
    )
    personal = tmp_path / "personal.yaml"
    personal.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "global_config": str(shared),
                "cvat": {"username": cfg.username, "password": cfg.password},
                "cache": {"images_root": str(tmp_path / "images")},
            }
        )
    )
    output = tmp_path / "fetched"
    result = _run_packaged_fetch(packaged_cveta2, personal, output)
    assert "Источник 'seed': CVAT" in result.stderr, (result.returncode, result.stdout, result.stderr)
    assert "Отбор задач:" in result.stderr
    assert "Обработка задач:" in result.stderr
    if scenario == "invalid-source":
        assert result.returncode != 0
        assert not result.stdout.strip()
        assert "Источник 'missing': S3 CSV" in result.stderr
        assert f"Cannot read required S3 CSV source: {missing_uri}" in result.stderr
        assert "saved to" not in result.stderr
        assert "Выгрузка завершена" not in result.stderr
        assert not (output / "dataset.csv").exists()
        assert not (output / "source-snapshot.yaml").exists()
        return

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["parent_id"] is None
    assert payload["directory"] == str(output)
    (source,) = payload["sources"]
    assert source["name"] == "seed"
    assert set(source["fetched"]) == expected_ids
    assert source["reused"] == source["skipped"] == []
    snapshot = LocalSourceFiles().read_snapshot(output)
    (seed,) = snapshot.sources
    assert seed.project_id == project.id
    assert {task.id for task in seed.tasks.values()} == expected_ids
    rows = pd.read_csv(output / "dataset.csv", keep_default_na=False)
    assert payload["rows"] == len(rows) > 0
    assert set(rows["source_id"]) == {"seed"}
    assert set(rows["source_task_id"]) <= expected_ids
    assert f"Dataset CSV saved to {output / 'dataset.csv'}" in result.stderr
    assert f"Source snapshot saved to {output / 'source-snapshot.yaml'}" in result.stderr
    assert "Выгрузка завершена" in result.stderr
    if scenario == "ignored-tasks":
        assert "Пропускаем 1 задач(а) из ignore-списка:" in result.stderr
        assert f"#{visible} 'normal'" in result.stderr
        assert f"#{silent} 'all-empty'" not in result.stderr
    else:
        assert "из ignore-списка:" not in result.stderr
