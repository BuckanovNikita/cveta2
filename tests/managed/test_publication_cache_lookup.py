"""The publication check looks in the image cache before it syncs."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pandas as pd
import pytest
import yaml

from cveta2 import ManagedDataset
from cveta2.adapters.files.cache_folders import FolderImageStore
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.models import ProjectInfo
from cveta2.domain.storage import CloudStorageInfo
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.fixtures.fake_cvat_project import LoadedFixtures
from tests.fixtures.fake_s3 import FakeS3Client
from tests.managed.test_verification import _add_cvat_source, make_publication_draft

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from cveta2.adapters.execution.progress import ProgressEvent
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


_SKIP_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")


@pytest.fixture(autouse=True)
def _restore_modes(tmp_path: Path) -> Iterator[None]:
    """Give the owner its access back after a state that took it away, so the tree can be removed."""
    yield
    for root, directories, files in tmp_path.walk():
        for path in (root / name for name in (*directories, *files)):
            if not path.is_symlink():
                path.chmod(path.lstat().st_mode | stat.S_IRWXU)


def make_read_only(root: Path) -> None:
    """Take write access away from *root* and every directory below it."""
    for directory in sorted((root, *(path for path in root.rglob("*") if path.is_dir())), reverse=True):
        directory.chmod(0o555)


def complete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    return cached_draft(tmp_path, monkeypatch)


def complete_unkeyed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    return cached_draft(tmp_path, monkeypatch, keyed=False)


def stripped_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    edit_rows(cached, image_path="")
    set_config(tmp_path, ignored_prefix="images")
    return cached


def symlinked_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    link = tmp_path / "shared-link"
    link.symlink_to(tmp_path / "shared", target_is_directory=True)
    set_config(tmp_path, cache_folders=[str(link)])
    return cached


def corrupt_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch)
    for project in cached.projects:
        (project / "val.jpg").write_bytes(b"not an image")
    return cached


def directory_at_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    (cached.projects[0] / "val.jpg").unlink()
    (cached.projects[0] / "val.jpg").mkdir()
    return cached


def link_at_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    outside = tmp_path / "outside.jpg"
    (cached.projects[0] / "val.jpg").rename(outside)
    (cached.projects[0] / "val.jpg").symlink_to(outside)
    return cached


def outside_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, keyed=False)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for name in NAMES:
        shutil.copy(cached.projects[0] / name, elsewhere / name)
    edit_rows(cached, image_path=[str(elsewhere / name) for name in NAMES])
    return cached


def no_image_path_column(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, keyed=False)
    rows = pd.read_csv(cached.directory / "dataset.csv")
    rows.drop(columns="image_path").to_csv(cached.directory / "dataset.csv", index=False)
    return cached


def read_only_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    (cached.projects[0] / "val.jpg").unlink()
    make_read_only(tmp_path / "shared")
    return cached


def unreadable_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cached:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    (cached.projects[0] / "val.jpg").chmod(0o000)
    return cached


type Arrange = Callable[[Path, pytest.MonkeyPatch], Cached]

NO_MISS = [
    pytest.param(complete, (), id="complete"),
    pytest.param(complete_unkeyed, (), id="complete_unkeyed"),
    pytest.param(stripped_prefix, (), id="stripped_prefix"),
    pytest.param(symlinked_root, (), id="symlinked_root"),
    pytest.param(corrupt_header, ("val.jpg",), id="corrupt_header"),
    pytest.param(directory_at_file, ("val.jpg",), id="directory_at_file"),
    pytest.param(link_at_file, ("val.jpg",), id="link_at_file"),
    pytest.param(outside_cache, NAMES, id="outside_cache"),
    pytest.param(no_image_path_column, NAMES, id="no_image_path_column"),
    pytest.param(read_only_folder, ("val.jpg",), id="read_only_folder", marks=_SKIP_ROOT),
    pytest.param(unreadable_copy, ("val.jpg",), id="unreadable_copy", marks=_SKIP_ROOT),
]


@pytest.mark.parametrize(("arrange", "quarantined"), NO_MISS)
def test_no_miss_state_makes_no_s3_request_and_matches_a_forced_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrange: Arrange, quarantined: tuple[str, ...]
) -> None:
    from dataclasses import replace

    from cveta2.adapters.files.managed_media import look_for_publication_media as look
    from cveta2.composition import managed_publication

    cached = arrange(tmp_path, monkeypatch)
    fast = check(cached, tmp_path / "fast")
    assert cached.s3.list_requests == []
    assert cached.s3.get_calls == []
    assert fast.changes.quarantined_images == quarantined
    monkeypatch.setattr(
        managed_publication, "look_for_publication_media", lambda *args: replace(look(*args), lacking=1)
    )
    forced = check(cached, tmp_path / "forced")  # the same tree: in a no-miss state the sync writes nothing
    assert len(cached.s3.list_requests) == 1
    assert outcome(forced) == outcome(fast)


def test_complete_cache_describes_each_project_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = complete(tmp_path, monkeypatch)
    result = check(cached)
    assert result.ready, result.blockers
    assert cached.cvat.call_counts["get_project"] == 1


def test_copy_missing_from_one_folder_syncs_and_restores_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = complete(tmp_path, monkeypatch)
    before = outcome(check(cached, tmp_path / "before"))
    (cached.projects[1] / "val.jpg").unlink()
    after = check(cached, tmp_path / "after")
    assert len(cached.s3.list_requests) == 1
    assert cached.s3.get_calls == []  # copied from the first folder, not downloaded
    assert (cached.projects[1] / "val.jpg").is_file()
    assert outcome(after) == before


def test_path_only_row_held_in_second_folder_syncs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = complete_unkeyed(tmp_path, monkeypatch)
    edit_rows(cached, image_path=[str(cached.projects[1] / name) for name in NAMES])
    (cached.projects[0] / "val.jpg").unlink()
    result = check(cached)
    assert len(cached.s3.list_requests) == 1
    assert result.preview_directory is not None
    rows = pd.read_csv(result.preview_directory / "dataset.csv")
    assert rows["image_path"].tolist() == [str(cached.projects[0] / name) for name in NAMES]
    local_root = ManagedDataset.open(result.preview_directory).metadata.images.local_root
    assert local_root == [str(project) for project in cached.projects]


def test_path_only_row_deleted_everywhere_is_downloaded_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = complete_unkeyed(tmp_path, monkeypatch)
    before = outcome(check(cached, tmp_path / "before"))
    for project in cached.projects:
        (project / "val.jpg").unlink()
    result = check(cached, tmp_path / "after")
    assert len(cached.s3.list_requests) == 1
    assert cached.s3.get_calls == ["bucket/images/val.jpg"]
    assert result.changes.quarantined_images == ()
    assert outcome(result) == before


def test_folder_switched_off_during_the_look_is_left_out_of_the_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cached = complete(tmp_path, monkeypatch)
    bad = tmp_path / "shared-1"
    original = FolderImageStore._mode_below

    def mode_below(root: Path, destination: Path) -> int:
        if root == bad:
            raise OSError(errno.EIO, "io error")
        return original(root, destination)

    monkeypatch.setattr(FolderImageStore, "_mode_below", staticmethod(mode_below))
    result = check(cached, tmp_path / "out")
    assert cached.s3.list_requests == []
    assert result.preview_directory is not None
    local_root = ManagedDataset.open(result.preview_directory).metadata.images.local_root
    assert local_root
    assert not any(str(bad) in root for root in local_root)
    rows = pd.read_csv(result.preview_directory / "dataset.csv")
    assert not any(str(bad) in cell for cell in rows["image_path"].astype(str))


def test_key_with_hash_claims_through_its_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = complete(tmp_path, monkeypatch)
    csv = cached.directory / "dataset.csv"
    rows = pd.read_csv(csv)
    image = cached.projects[1] / "a#1.jpg"
    shutil.copy(cached.projects[1] / "train.jpg", image)
    cached.s3.objects["bucket/images/a#1.jpg"] = image.read_bytes()
    added = rows.iloc[0].to_dict() | {
        "image_name": "a#1.jpg",
        "split": "test",
        "image_path": str(image),
        "s3_image_path": "s3://bucket/images/a#1.jpg",
    }
    pd.concat([rows, pd.DataFrame([added])], ignore_index=True).to_csv(csv, index=False)
    result = check(cached)
    assert len(cached.s3.list_requests) == 1
    assert (cached.projects[0] / "a#1.jpg").is_file()
    assert result.changes.quarantined_images == ()


def test_renamed_project_syncs_into_its_new_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = cached_draft(tmp_path, monkeypatch, folders=1, keyed=False)
    old = cached.projects[0].rename(cached.projects[0].with_name("Old name.123"))
    edit_rows(cached, image_path=[str(old / name) for name in NAMES])
    result = check(cached)
    assert len(cached.s3.list_requests) == 1
    assert all((cached.projects[0] / name).is_file() for name in NAMES)
    assert result.changes.quarantined_images == ()


@_SKIP_ROOT
def test_listing_miss_does_not_need_a_writable_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = second_candidate_key(tmp_path, monkeypatch)
    make_read_only(tmp_path / "shared")
    result = check(cached)
    assert len(cached.s3.list_requests) == 1
    assert result.changes.quarantined_images == ()


def test_first_declared_project_lacking_the_file_syncs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = cached_draft(tmp_path, monkeypatch, folders=1)
    _add_cvat_source(cached.directory, 456)
    cached.cvat.other_projects = [ProjectInfo(id=456, name="Other")]
    edit_rows(cached, image_path="")
    later = cached.projects[0].with_name("Other.456")
    later.mkdir()
    for name in NAMES:
        (cached.projects[0] / name).rename(later / name)
    result = check(cached)
    assert len(cached.s3.list_requests) == 2
    assert result.preview_directory is not None
    rows = pd.read_csv(result.preview_directory / "dataset.csv")
    assert rows["image_path"].tolist() == [str(cached.projects[0] / name) for name in NAMES]


def test_key_resolves_to_the_declared_project_whose_storage_takes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cached = cached_draft(tmp_path, monkeypatch)
    # Declared before the one holding the files: another bucket, then another prefix of the same bucket.
    storages = {
        123: CloudStorageInfo(id=2, bucket="other-bucket", prefix="", endpoint_url="https://other.example"),
        456: CloudStorageInfo(id=3, bucket="bucket", prefix="elsewhere", endpoint_url="https://s3.example"),
        999: CloudStorageInfo(id=1, bucket="bucket", prefix="images", endpoint_url="https://s3.example"),
    }
    for project_id in (456, 999):
        _add_cvat_source(cached.directory, project_id)
    cached.cvat.other_projects = [ProjectInfo(id=456, name="Prefixed"), ProjectInfo(id=999, name="Holder")]
    monkeypatch.setattr(cached.cvat, "get_project_cloud_storage", storages.__getitem__)
    edit_rows(cached, image_path="")
    held = [project.with_name("Holder.999") for project in cached.projects]
    for first, second in zip(cached.projects, held, strict=True):
        second.mkdir()
        for name in NAMES:
            first.joinpath(name).rename(second / name)
    result = check(cached)
    assert cached.s3.list_requests == []
    assert cached.s3.get_calls == []
    assert result.changes.quarantined_images == ()
    assert result.preview_directory is not None
    rows = pd.read_csv(result.preview_directory / "dataset.csv")
    assert rows["image_path"].tolist() == [str(held[0] / name) for name in NAMES]


def test_relative_image_path_claims_its_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = complete_unkeyed(tmp_path, monkeypatch)
    edit_rows(cached, image_path=[os.path.relpath(cached.projects[0] / name, cached.directory) for name in NAMES])
    (cached.projects[1] / "val.jpg").unlink()
    check(cached)
    assert len(cached.s3.list_requests) == 1
    assert (cached.projects[1] / "val.jpg").is_file()


def test_real_path_claims_through_a_symlinked_folder_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = symlinked_root(tmp_path, monkeypatch)
    edit_rows(cached, image_path=[str(cached.projects[0] / name) for name in NAMES], s3_image_path="")
    (cached.projects[0] / "val.jpg").unlink()
    check(cached)
    assert len(cached.s3.list_requests) == 1
    assert cached.s3.get_calls == ["bucket/images/val.jpg"]
    assert (cached.projects[0] / "val.jpg").is_file()


def test_unreachable_cvat_starts_no_sync_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    cached = complete(tmp_path, monkeypatch)

    def offline(*_: object) -> None:
        raise Cveta2Error("offline")

    monkeypatch.setattr("cveta2.composition.client.open_sdk_api", offline)
    stages: list[str] = []

    def observe(event: ProgressEvent) -> None:
        if event.status == "started":
            stages.append(event.stage)

    with ManagedDataset.observe_progress(observe):
        result = check(cached)
    assert result.ready, result.blockers
    assert "Синхронизация кэша изображений" not in stages
    assert any("Синхронизация кэша изображений CVAT недоступна" in line for line in capture_logs)


@pytest.mark.parametrize("error", [OSError("disk gone"), ValueError("embedded null character in path")])
def test_failed_look_warns_and_falls_back_to_the_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], error: Exception
) -> None:
    cached = complete(tmp_path, monkeypatch)

    def broken(*_: object) -> None:
        raise error

    monkeypatch.setattr("cveta2.composition.managed_publication.look_for_publication_media", broken)
    result = check(cached)
    assert result.ready, result.blockers
    assert len(cached.s3.list_requests) == 1
    assert any("Поиск изображений в кэше не завершён" in line for line in capture_logs)


@pytest.mark.parametrize("miss", [False, True])
def test_linked_project_directory_warns_once_per_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str], *, miss: bool
) -> None:
    cached = complete(tmp_path, monkeypatch)
    link = cached.projects[0].with_name("Link.999")
    link.symlink_to(tmp_path, target_is_directory=True)
    if miss:
        (cached.projects[1] / "val.jpg").unlink()
    result = check(cached)
    assert result.ready, result.blockers
    assert len(cached.s3.list_requests) == int(miss)
    assert sum(f"Каталог {link} общего каталога кэша не читается" in line for line in capture_logs) == 1


def test_real_path_claims_the_absent_current_directory_through_a_symlinked_folder_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only "Old name.123" is on disk; the cells name the real path of the current-name directory.
    cached = symlinked_root(tmp_path, monkeypatch)
    cached.projects[0].rename(cached.projects[0].with_name("Old name.123"))
    edit_rows(cached, image_path=[str(cached.projects[0] / name) for name in NAMES], s3_image_path="")
    result = check(cached)
    assert len(cached.s3.list_requests) == 1
    assert all((cached.projects[0] / name).is_file() for name in NAMES)
    assert result.changes.quarantined_images == ()


def test_complete_cache_says_no_sync_is_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    check(complete(tmp_path, monkeypatch))
    assert any("Все 2 изображений датасета уже есть в общих каталогах кэша" in line for line in capture_info_logs)
    assert not any("синхронизируем кэш" in line for line in capture_info_logs)


def test_miss_says_how_many_images_are_lacking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    cached = complete(tmp_path, monkeypatch)
    (cached.projects[1] / "val.jpg").unlink()
    check(cached)
    assert any("не хватает 1 из 2 изображений датасета" in line for line in capture_info_logs)
    assert not any("изображений датасета уже есть" in line for line in capture_info_logs)


def test_listing_miss_says_the_listing_is_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    check(second_candidate_key(tmp_path, monkeypatch))
    assert any("Для 2 изображений датасета нужен список объектов S3" in line for line in capture_info_logs)


@_SKIP_ROOT
def test_no_writable_folder_names_the_project_and_the_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    check(read_only_folder(tmp_path, monkeypatch))
    assert not any("изображений датасета уже есть" in line for line in capture_info_logs)
    warnings = [
        line
        for line in capture_info_logs
        if "Проект CVAT 123: 1 изображений" in line and "ни один общий каталог кэша" in line
    ]
    assert len(warnings) == 1


@_SKIP_ROOT
def test_unreadable_copy_gets_the_folder_read_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    cached = unreadable_copy(tmp_path, monkeypatch)
    check(cached)
    assert any("не удалось прочитать" in line and str(cached.projects[0]) in line for line in capture_logs)
    assert any("Проект CVAT 123: 1 изображений" in line for line in capture_logs)


def test_link_at_file_gets_the_folder_read_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    check(link_at_file(tmp_path, monkeypatch))
    assert any("не удалось прочитать" in line and "NotADirectoryError" in line for line in capture_logs)


def test_failed_look_logs_only_its_own_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    cached = complete(tmp_path, monkeypatch)

    def broken(*_: object) -> None:
        raise OSError("disk gone")

    monkeypatch.setattr("cveta2.composition.managed_publication.look_for_publication_media", broken)
    check(cached)
    assert any("Поиск изображений в кэше не завершён" in line for line in capture_info_logs)
    assert not any("изображений датасета" in line for line in capture_info_logs)
