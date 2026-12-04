"""The publication check looks in the image cache before it syncs."""

from __future__ import annotations

import json
import shutil
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pandas as pd
import yaml

from cveta2 import ManagedDataset
from cveta2.domain.models import ProjectInfo
from cveta2.domain.storage import CloudStorageInfo
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.fixtures.fake_cvat_project import LoadedFixtures
from tests.fixtures.fake_s3 import FakeS3Client
from tests.managed.test_verification import make_publication_draft

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from cveta2.domain.managed.publication import ManagedPublicationPreview

NAMES = ("train.jpg", "val.jpg")


@dataclass(frozen=True)
class Cached:
    """A publication draft, its fakes and the project directory in each shared cache folder."""

    directory: Path
    s3: FakeS3Client
    cvat: FakeCvatApi
    projects: tuple[Path, ...]  # Steel.123 in each folder, in folder order


def cached_draft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, folders: int = 2, keyed: bool = True) -> Cached:
    """Build a draft whose images lie in every folder and, with *keyed*, also carry their S3 key."""
    directory, _ = make_publication_draft(tmp_path, monkeypatch)
    roots = [tmp_path / "shared"]
    for index in range(1, folders):
        roots.append(tmp_path / f"shared-{index}")
        shutil.copytree(roots[0], roots[-1])
    set_config(tmp_path, cache_folders=[str(root) for root in roots])
    projects = tuple(root / "images" / "steel" / "Steel.123" for root in roots)
    if keyed:
        rows = pd.read_csv(directory / "dataset.csv")
        rows["s3_image_path"] = [f"s3://bucket/images/{name}" for name in rows["image_name"]]
        rows.to_csv(directory / "dataset.csv", index=False)
    cloud = CloudStorageInfo(id=1, bucket="bucket", prefix="images", endpoint_url="https://s3.example")
    cvat = FakeCvatApi(LoadedFixtures(ProjectInfo(id=123, name="Steel"), [], [], {}), cloud_storage=cloud)
    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", lambda *_: nullcontext(cvat))
    s3 = FakeS3Client({f"bucket/images/{name}": (projects[0] / name).read_bytes() for name in NAMES})
    monkeypatch.setattr("cveta2.adapters.s3.download.make_s3_client", lambda _: s3)
    return Cached(directory, s3, cvat, projects)


def set_config(tmp_path: Path, **keys: object) -> None:
    """Set top-level keys of config-projects.yaml; ``ignored_prefix`` goes to the steel project."""
    config = tmp_path / "config-projects.yaml"
    settings = yaml.safe_load(config.read_bytes())
    if "ignored_prefix" in keys:
        settings["projects"]["steel"]["ignored_prefix"] = keys.pop("ignored_prefix")
    settings.update(keys)
    config.write_text(yaml.safe_dump(settings))


def edit_rows(cached: Cached, **columns: str | list[str]) -> None:
    """Overwrite whole columns of dataset.csv; a list gives one value per row."""
    rows = pd.read_csv(cached.directory / "dataset.csv")
    for column, value in columns.items():
        rows[column] = value
    rows.to_csv(cached.directory / "dataset.csv", index=False)


def check(cached: Cached, output: Path | None = None) -> ManagedPublicationPreview:
    return ManagedDataset.open(cached.directory).verify(for_publish=True, output=output)


def outcome(result: ManagedPublicationPreview) -> tuple[object, ...]:
    """Everything a check publishes or reports, for comparing two runs."""
    issues = json.loads(result.report_path.read_bytes())["issues"]
    files = None
    if result.preview_directory is not None:
        files = tuple((result.preview_directory / name).read_bytes() for name in ("dataset.csv", "dataset.yaml"))
    codes = [(issue["code"], issue.get("row_position")) for issue in issues]
    return result.blockers, result.changes, codes, result.errors_csv.read_bytes(), files


def second_candidate_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    """Rows found only by key, in a project whose ignored prefix gives each key a second candidate."""
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    edit_rows(cached, image_path="")
    (cached.projects[0] / "images").mkdir()
    for name in NAMES:  # "images/alt" strips nothing, so the key lands below images/
        shutil.copy(cached.projects[0] / name, cached.projects[0] / "images" / name)
    set_config(tmp_path, ignored_prefix="images/alt")
    return cached


def test_second_candidate_key_resolves_from_the_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = second_candidate_key(tmp_path, monkeypatch)
    result = check(cached)
    assert len(cached.s3.list_requests) == 1
    assert result.changes.quarantined_images == ()
