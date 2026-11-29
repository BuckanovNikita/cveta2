"""Tests for local image lookup confinement and output exclusion."""

import os
from pathlib import Path

import pytest

from cveta2.adapters.files.image_search import resolve_images, resolve_images_in_cache_folders

_NOT_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
_UNREADABLE = "общего каталога кэша не читается"


class TestLookupConfinement:
    """A lookup never returns a file outside the searched directory."""

    @pytest.mark.parametrize("escaping", ["parent", "absolute", "nested-parent"])
    def test_escaping_name_is_not_found_and_named_in_a_warning(
        self, tmp_path: Path, capture_logs: list[str], escaping: str
    ) -> None:
        search = tmp_path / "images"
        (search / "sub").mkdir(parents=True)
        (tmp_path / "private.jpg").write_bytes(b"secret")
        # Same basename inside the search tree: the basename fallback must not
        # silently substitute it for the rejected path either.
        (search / "sub" / "private.jpg").write_bytes(b"inside")
        name = {
            "parent": "../private.jpg",
            "absolute": str(tmp_path / "private.jpg"),
            "nested-parent": "sub/../../private.jpg",
        }[escaping]

        found, missing = resolve_images([name, "sub/private.jpg"], [search])

        assert found == {"sub/private.jpg": search / "sub" / "private.jpg"}
        assert missing == [name]
        assert any(name in message for message in capture_logs)


class TestOutputExclusion:
    """Files located under the excluded output directory are never returned."""

    @pytest.mark.parametrize("nested", [False, True])
    def test_file_alias_to_output_does_not_hide_a_later_source(self, tmp_path: Path, *, nested: bool) -> None:
        output = tmp_path / "output"
        output.mkdir()
        old_image = output / "a.jpg"
        old_image.write_bytes(b"old output")
        aliases = tmp_path / "aliases"
        alias_dir = aliases / "nested" if nested else aliases
        alias_dir.mkdir(parents=True)
        (alias_dir / "a.jpg").symlink_to(old_image)
        source = tmp_path / "source"
        source.mkdir()
        (source / "a.jpg").write_bytes(b"current source")

        found, missing = resolve_images(["a.jpg"], [aliases, source], exclude=output)

        assert missing == []
        assert found == {"a.jpg": source / "a.jpg"}
        assert old_image.read_bytes() == b"old output"

    def test_output_copy_is_skipped_in_both_lookup_passes(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        (data / "raw").mkdir(parents=True)
        (data / "yolo" / "images").mkdir(parents=True)
        (data / "raw" / "a.jpg").write_bytes(b"source")
        (data / "yolo" / "images" / "a.jpg").write_bytes(b"old output")
        (data / "yolo" / "images" / "b.jpg").write_bytes(b"old output")

        found, missing = resolve_images(["a.jpg", "yolo/images/b.jpg"], [data], exclude=data / "yolo")

        assert found == {"a.jpg": data / "raw" / "a.jpg"}
        assert missing == ["yolo/images/b.jpg"]


def test_a_name_in_two_project_directories_is_missing(tmp_path: Path) -> None:
    images = tmp_path / "a" / "images"
    for project in ("o/p.1", "o/q.2"):
        (images / project).mkdir(parents=True)
        (images / project / "x.jpg").write_bytes(b"x")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images])
    assert found == {}
    assert missing == ["x.jpg"]
    assert ambiguous == 1


def test_the_same_project_directory_in_two_folders_is_not_ambiguous(tmp_path: Path) -> None:
    roots = [tmp_path / "a" / "images", tmp_path / "b" / "images"]
    for root in roots:
        (root / "o" / "p.1").mkdir(parents=True)
        (root / "o" / "p.1" / "x.jpg").write_bytes(b"x")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, roots)
    assert found == {"x.jpg": roots[0] / "o" / "p.1" / "x.jpg"}
    assert missing == []
    assert ambiguous == 0


def test_a_name_below_a_project_directory_is_found_recursively(tmp_path: Path) -> None:
    images = tmp_path / "a" / "images"
    (images / "o" / "p.1" / "sub").mkdir(parents=True)
    (images / "o" / "p.1" / "sub" / "x.jpg").write_bytes(b"x")
    found, _missing, _ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images, tmp_path / "absent"])
    assert found == {"x.jpg": images / "o" / "p.1" / "sub" / "x.jpg"}


def test_a_project_directory_held_only_by_a_later_folder_is_found_there(tmp_path: Path) -> None:
    roots = [tmp_path / "a" / "images", tmp_path / "b" / "images"]
    (roots[0] / "o" / "p.1").mkdir(parents=True)
    (roots[1] / "o" / "p.1").mkdir(parents=True)
    (roots[1] / "o" / "p.1" / "x.jpg").write_bytes(b"x")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg", "y.jpg"}, roots)
    assert found == {"x.jpg": roots[1] / "o" / "p.1" / "x.jpg"}
    assert missing == ["y.jpg"]
    assert ambiguous == 0


def test_only_project_directories_of_the_folders_are_searched(tmp_path: Path) -> None:
    images = tmp_path / "a" / "images"
    (images / "o" / "p.1").mkdir(parents=True)
    (images / "x.jpg").write_bytes(b"x")
    (images / "o" / "y.jpg").write_bytes(b"y")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg", "y.jpg"}, [images])
    assert found == {}
    assert missing == ["x.jpg", "y.jpg"]
    assert ambiguous == 0


def test_cache_folder_search_never_returns_an_unsafe_or_excluded_file(tmp_path: Path) -> None:
    images = tmp_path / "a" / "images"
    project = images / "o" / "p.1"
    (project / "out").mkdir(parents=True)
    (project / "out" / "old.jpg").write_bytes(b"old")
    (images / "o" / "secret.jpg").write_bytes(b"secret")
    found, missing, ambiguous = resolve_images_in_cache_folders(
        {"old.jpg", "../secret.jpg"}, [images], exclude=project / "out"
    )
    assert found == {}
    assert missing == ["../secret.jpg", "old.jpg"]
    assert ambiguous == 0


def _two_projects(images: Path, first: str, second: str) -> None:
    """Put ``x.jpg`` into two project directories of one ``images/`` root."""
    for project, content in ((first, b"first"), (second, b"second")):
        (images / project).mkdir(parents=True)
        (images / project / "x.jpg").write_bytes(content)


def test_directories_left_by_a_project_rename_are_one_project(tmp_path: Path) -> None:
    images = tmp_path / "a" / "images"
    _two_projects(images, "o/old.12", "o/new.12")
    (images / "o" / "old.12" / "y.jpg").write_bytes(b"only in the old directory")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg", "y.jpg"}, [images])
    assert found == {"x.jpg": images / "o" / "new.12" / "x.jpg", "y.jpg": images / "o" / "old.12" / "y.jpg"}
    assert missing == []
    assert ambiguous == 0


def test_a_renamed_project_is_taken_from_the_first_folder_that_holds_the_file(tmp_path: Path) -> None:
    roots = [tmp_path / "a" / "images", tmp_path / "b" / "images"]
    (roots[0] / "o" / "old.12").mkdir(parents=True)
    (roots[0] / "o" / "old.12" / "x.jpg").write_bytes(b"old name, first folder")
    (roots[1] / "o" / "new.12").mkdir(parents=True)
    (roots[1] / "o" / "new.12" / "x.jpg").write_bytes(b"new name, second folder")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, roots)
    assert found == {"x.jpg": roots[0] / "o" / "old.12" / "x.jpg"}
    assert missing == []
    assert ambiguous == 0


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param("o/a.1", "o/b.2", id="two-ids"),
        pytest.param("p/a.1", "o/a.1", id="two-organizations"),
        pytest.param("o/x", "o/y", id="no-id-suffix"),
        pytest.param("o/12", "o/x.12", id="bare-number-is-not-an-id"),
        pytest.param("o/a.x1", "o/b.x1", id="suffix-is-not-digits"),
    ],
)
def test_a_name_in_two_projects_stays_ambiguous(tmp_path: Path, first: str, second: str) -> None:
    images = tmp_path / "a" / "images"
    _two_projects(images, first, second)
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images])
    assert found == {}
    assert missing == ["x.jpg"]
    assert ambiguous == 1


@_NOT_ROOT
def test_an_unreadable_organization_directory_is_skipped_with_a_warning(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    images = tmp_path / "a" / "images"
    _two_projects(images, "o/p.1", "o2/q.2")
    (images / "o").chmod(0o000)
    try:
        found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images])
    finally:
        (images / "o").chmod(0o755)
    warnings = [message for message in capture_logs if _UNREADABLE in message]
    assert len(warnings) == 1
    assert f"{images / 'o'} " in warnings[0]
    assert found == {"x.jpg": images / "o2" / "q.2" / "x.jpg"}
    assert missing == []
    assert ambiguous == 0


@_NOT_ROOT
@pytest.mark.parametrize("mode", [0o000, 0o400])
def test_an_unreadable_project_directory_is_skipped_with_a_warning(
    tmp_path: Path, capture_logs: list[str], mode: int
) -> None:
    images = tmp_path / "a" / "images"
    _two_projects(images, "o/p.1", "o2/q.2")
    (images / "o" / "p.1").chmod(mode)
    try:
        found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images])
    finally:
        (images / "o" / "p.1").chmod(0o755)
    warnings = [message for message in capture_logs if _UNREADABLE in message]
    assert len(warnings) == 1
    assert f"{images / 'o' / 'p.1'} " in warnings[0]
    assert found == {"x.jpg": images / "o2" / "q.2" / "x.jpg"}
    assert missing == []
    assert ambiguous == 0


def test_a_missing_images_root_is_skipped_without_a_warning(tmp_path: Path, capture_logs: list[str]) -> None:
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [tmp_path / "absent" / "images"])
    assert found == {}
    assert missing == ["x.jpg"]
    assert ambiguous == 0
    assert capture_logs == []
