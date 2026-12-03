"""Bundle policy regression contracts."""

import os
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pandas as pd
import pytest

from cveta2.adapters.files.bundle_paths import LocalRoots
from cveta2.domain.bundle.models import ImageRoots, UploadError, refuse_url_roots


def test_roots_resolve_symlinks_and_use_path_boundaries(tmp_path: Path) -> None:
    root = tmp_path / "images"
    root.mkdir()
    outside = tmp_path / "images-other"
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    paths = [
        str(root / "ok.png"),
        str(root / "escape" / "bad.png"),
        str(outside / "bad.png"),
    ]
    roots = LocalRoots()
    assert roots.check_local_root(str(root)) == str(root.resolve())
    assert roots.uncovered_paths(pd.DataFrame({"image_path": paths}), ImageRoots(local_root=[str(root)])) == [
        str(outside / "bad.png")
    ]


@pytest.mark.parametrize("value", ["relative.png", "", None, "s3://bucket/a.png", "bad\x00path"])
def test_malformed_or_relative_image_paths_block(value: object) -> None:
    with pytest.raises(UploadError):
        LocalRoots().uncovered_paths(pd.DataFrame({"image_path": [value]}), ImageRoots())


def test_every_root_is_checked_and_an_unused_missing_root_is_skipped(tmp_path: Path, capture_logs: list[str]) -> None:
    frame = pd.DataFrame({"image_path": [str(tmp_path / "image.png")]})
    roots = ImageRoots(local_root=[str(tmp_path), str(tmp_path / "missing")])
    assert LocalRoots().uncovered_paths(frame, roots) == []
    assert len([m for m in capture_logs if str(tmp_path / "missing") in m]) == 1


def test_unavailable_root_without_rows_is_skipped_with_one_warning(tmp_path: Path, capture_logs: list[str]) -> None:
    frame = pd.DataFrame({"image_path": [str(tmp_path / "image.png")]})
    usable = LocalRoots().usable_local_roots(frame, [str(tmp_path), str(tmp_path / "missing")])
    assert usable == [str(tmp_path.resolve())]
    assert len([m for m in capture_logs if str(tmp_path / "missing") in m]) == 1


def test_unavailable_root_holding_a_row_is_reported_as_today(tmp_path: Path) -> None:
    frame = pd.DataFrame({"image_path": [str(tmp_path / "missing" / "image.png")]})
    with pytest.raises(UploadError, match="Cannot use local root"):
        LocalRoots().usable_local_roots(frame, [str(tmp_path / "missing")])


@pytest.mark.parametrize("row_spelling", ["real", "configured"])
def test_unavailable_root_spelled_through_a_link_holds_a_row_of_either_spelling(
    tmp_path: Path, capture_logs: list[str], row_spelling: str
) -> None:
    real = tmp_path / "disk" / "cache"
    link = tmp_path / "mnt-cache"
    # The disk is not mounted: the link is there, its target is gone.
    link.symlink_to(real, target_is_directory=True)
    # Single-directory fetch writes the resolved path; the draft keeps the root as configured.
    row = {"real": real, "configured": link}[row_spelling] / "x.jpg"
    frame = pd.DataFrame({"image_path": [str(row)]})
    for root in (str(link), str(real)):
        with pytest.raises(UploadError, match="Cannot use local root"):
            LocalRoots().uncovered_paths(frame, ImageRoots(local_root=[root]))
    assert [message for message in capture_logs if "корень пропущен" in message] == []


def test_unavailable_relative_root_holds_a_row_below_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_logs: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    frame = pd.DataFrame({"image_path": [str(tmp_path / "missing" / "x.jpg")]})
    with pytest.raises(UploadError, match="Cannot use local root"):
        LocalRoots().usable_local_roots(frame, ["missing"])
    assert capture_logs == []


def test_a_frame_without_image_path_holds_no_rows(tmp_path: Path) -> None:
    assert LocalRoots().usable_local_roots(pd.DataFrame({"x": [1]}), [str(tmp_path / "missing")]) == []


@pytest.mark.parametrize("root", ["", "bad\x00root"])
def test_an_empty_or_malformed_root_is_reported_as_today(root: str) -> None:
    with pytest.raises(UploadError, match="nonempty directory paths"):
        LocalRoots().usable_local_roots(pd.DataFrame({"x": [1]}), [root])


def test_s3_roots_are_independent_and_boundary_checked() -> None:
    checks = LocalRoots()
    roots = ImageRoots(s3_root=["s3://bucket/prefix"])
    checks.check_s3_paths(pd.DataFrame({"s3_image_path": ["", None, "s3://bucket/prefix/a.png"]}), roots)
    for value in [
        "s3://bucket/prefix-other/a.png",
        "s3://other/prefix/a.png",
        "https://bucket/prefix/a",
    ]:
        with pytest.raises(UploadError):
            checks.check_s3_paths(pd.DataFrame({"s3_image_path": [value]}), roots)


@pytest.mark.parametrize(
    "root",
    [
        "https://bucket/a",
        "s3:///a",
        "s3://bucket/a/../b",
        "s3://bucket//prefix",
        "s3://bucket/prefix//",
    ],
)
def test_invalid_s3_root_blocks_even_without_references(root: str) -> None:
    with pytest.raises(UploadError):
        LocalRoots().check_s3_paths(pd.DataFrame(), ImageRoots(s3_root=[root]))


def test_bucket_relative_keys_resolve_only_to_one_approved_bucket() -> None:
    checks = LocalRoots()
    frame = pd.DataFrame({"s3_image_path": ["prefix/a.png"]})
    checks.check_s3_paths(frame, ImageRoots(s3_root=["s3://bucket/prefix"]))
    checks.check_s3_paths(frame, ImageRoots(s3_root=["s3://bucket/prefix", "s3://bucket/prefix/a.png"]))
    with pytest.raises(UploadError, match="outside approved"):
        checks.check_s3_paths(
            frame,
            ImageRoots(s3_root=["s3://bucket/prefix", "s3://other/prefix"]),
        )
    with pytest.raises(UploadError, match="outside approved"):
        checks.check_s3_paths(frame, ImageRoots(s3_root=["s3://bucket/different"]))


@pytest.mark.parametrize(
    "value",
    [
        "prefix/../a.png",
        "prefix//a.png",
        "prefix/a.png?secret=1",
        "/prefix/a.png",
        "prefix/a.png/",
        "s3://bucket//prefix/a.png",
        "s3://bucket/prefix/a.png/",
        "s3://bucket/",
    ],
)
def test_bucket_relative_keys_reject_traversal_and_ambiguous_segments(
    value: str,
) -> None:
    with pytest.raises(UploadError):
        LocalRoots().check_s3_paths(
            pd.DataFrame({"s3_image_path": [value]}),
            ImageRoots(s3_root=["s3://bucket"]),
        )


@pytest.mark.parametrize("root", ["s3://bucket/", "s3://bucket/prefix/"])
def test_one_trailing_root_separator_preserves_key_boundaries(root: str) -> None:
    LocalRoots().check_s3_paths(
        pd.DataFrame({"s3_image_path": ["prefix/a.png", "s3://bucket/prefix/b.png"]}),
        ImageRoots(s3_root=[root]),
    )


def test_unreadable_unused_root_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "unused"
    root.mkdir()
    original = os.scandir

    def inaccessible(path: Path) -> AbstractContextManager[Iterator[os.DirEntry[str]]]:
        if path == root:
            raise PermissionError("root cannot be read")
        return original(path)

    monkeypatch.setattr(os, "scandir", inaccessible)
    with pytest.raises(UploadError, match=r"cannot|Cannot|access"):
        LocalRoots().check_local_root(str(root))


def test_missing_files_lists_absent_image_paths(tmp_path: Path) -> None:
    present = tmp_path / "present.png"
    present.write_bytes(b"image")
    deleted = tmp_path / "deleted.png"
    frame = pd.DataFrame({"image_path": [str(present), str(deleted), str(deleted), ""]})
    assert LocalRoots().missing_files(frame) == [str(deleted)]


SECRET_URL = "s3://reader:hunter2@bucket/images/a.png"


def _message(frame: pd.DataFrame, roots: ImageRoots) -> str:
    with pytest.raises(UploadError) as caught:
        LocalRoots().check_s3_paths(frame, roots)
    return str(caught.value)


def test_rejected_s3_image_path_is_named_by_row_without_its_value() -> None:
    frame = pd.DataFrame({"s3_image_path": ["s3://bucket/images/ok.png", SECRET_URL]})
    message = _message(frame, ImageRoots(s3_root=["s3://bucket/images"]))
    assert "s3_image_path, row 3" in message
    assert "hunter2" not in message
    assert "reader" not in message


def test_rejected_s3_root_is_named_by_position_without_its_value() -> None:
    message = _message(pd.DataFrame({"s3_image_path": []}), ImageRoots(s3_root=["s3://bucket/a", SECRET_URL]))
    assert "images.s3_root entry 2" in message
    assert "hunter2" not in message


def test_s3_image_path_outside_roots_is_named_by_row_without_its_value() -> None:
    frame = pd.DataFrame({"s3_image_path": ["s3://other/private-name.png"]})
    message = _message(frame, ImageRoots(s3_root=["s3://bucket/images"]))
    assert "s3_image_path, row 2" in message
    assert "outside approved S3 roots" in message
    assert "private-name" not in message


def test_non_string_s3_image_path_is_named_by_row_without_its_value() -> None:
    message = _message(pd.DataFrame({"s3_image_path": [81726354]}), ImageRoots(s3_root=["s3://bucket/images"]))
    assert "s3_image_path, row 2" in message
    assert "81726354" not in message


def test_unparseable_s3_image_path_is_named_by_row_without_its_value() -> None:
    frame = pd.DataFrame({"s3_image_path": ["s3://[private-host/a.png"]})
    message = _message(frame, ImageRoots(s3_root=["s3://bucket/images"]))
    assert "s3_image_path, row 2" in message
    assert "private-host" not in message


CREDENTIAL_PATHS = [
    "https://reader:hunter2@host/images/a.png",
    "s3://reader:hunter2@bucket/images/a.png",
    "reader:hunter2@host/images/a.png",
    "/mnt/https://reader:hunter2@host/images/a.png",
    "//reader:hunter2@host/images/a.png",
]


def _uncovered_message(values: list[object]) -> str:
    with pytest.raises(UploadError) as caught:
        LocalRoots().uncovered_paths(pd.DataFrame({"image_path": values}), ImageRoots())
    return str(caught.value)


@pytest.mark.parametrize("value", CREDENTIAL_PATHS)
def test_url_shaped_image_path_is_named_by_row_without_its_value(tmp_path: Path, value: str) -> None:
    message = _uncovered_message([str(tmp_path / "ok.png"), value])
    assert "image_path, row 3" in message
    assert "hunter2" not in message
    assert "reader" not in message


def test_non_string_image_path_is_named_by_row_without_its_value() -> None:
    message = _uncovered_message([81726354])
    assert "image_path, row 2" in message
    assert "81726354" not in message


@pytest.mark.parametrize("value", ["images/val.png", "images/a@b.png", ""])
def test_local_image_path_is_still_printed(value: str) -> None:
    assert repr(value) in _uncovered_message([value])


def test_missing_files_leave_url_shaped_cells_to_the_row_check(tmp_path: Path) -> None:
    local = str(tmp_path / "team:a@b" / "photo@2x.png")
    frame = pd.DataFrame({"image_path": [*CREDENTIAL_PATHS, local]})
    assert LocalRoots().missing_files(frame) == [local]


URL_ROOT_REFUSAL = "Local root must be an absolute directory path, not a URL"


@pytest.mark.parametrize(
    "root", ["https://reader:hunter2@host/images", "reader:hunter2@host/images", "//reader:hunter2@host/images"]
)
def test_url_shaped_local_root_is_refused_before_any_file_access(root: str, capture_logs: list[str]) -> None:
    with pytest.raises(UploadError) as checked:
        LocalRoots().check_local_root(root)
    frame = pd.DataFrame({"image_path": ["/data/a.png"]})
    with pytest.raises(UploadError) as listed:
        LocalRoots().usable_local_roots(frame, [root])
    assert str(checked.value) == str(listed.value) == URL_ROOT_REFUSAL
    assert capture_logs == []


def test_absolute_root_with_at_sign_and_colon_is_still_a_local_path(tmp_path: Path, capture_logs: list[str]) -> None:
    root = tmp_path / "team:a@b"
    root.mkdir()
    assert LocalRoots().check_local_root(str(root)) == str(root.resolve())
    missing = str(tmp_path / "gone:a@b")
    assert LocalRoots().usable_local_roots(pd.DataFrame({"image_path": ["/data/a.png"]}), [missing]) == []
    assert len([m for m in capture_logs if missing in m]) == 1


def test_relative_root_with_at_sign_is_refused_asking_for_the_absolute_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "photos@2024").mkdir()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(UploadError) as flagged:
        refuse_url_roots(["/data", "photos@2024"], "--local-root")
    assert str(flagged.value) == f"{URL_ROOT_REFUSAL}: --local-root entry 2"
    with pytest.raises(UploadError, match=URL_ROOT_REFUSAL):
        LocalRoots().check_local_root("photos@2024")
    absolute = str(tmp_path / "photos@2024")
    refuse_url_roots([absolute], "--local-root")
    assert LocalRoots().check_local_root(absolute) == str((tmp_path / "photos@2024").resolve())


def test_relative_root_without_url_shape_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "images").mkdir()
    monkeypatch.chdir(tmp_path)
    refuse_url_roots(["images"], "--local-root")
    assert LocalRoots().check_local_root("images") == str((tmp_path / "images").resolve())


def test_local_root_errors_still_print_the_local_path(tmp_path: Path) -> None:
    missing = str(tmp_path / "gone:a@b")
    with pytest.raises(UploadError, match=re.escape(f"Cannot use local root {missing!r}")):
        LocalRoots().check_local_root(missing)
    file = tmp_path / "file"
    file.write_bytes(b"")
    with pytest.raises(UploadError, match=re.escape(f"Local root is not a directory: {str(file)!r}")):
        LocalRoots().check_local_root(str(file))
