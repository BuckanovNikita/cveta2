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


def _linked_tree(tmp_path: Path, level: str) -> tuple[Path, Path]:
    """Build a folder whose *level* below ``a`` is a symlink to a real tree that holds ``x.jpg`` in a project.

    Returns the folder's ``images/`` root and the link.
    """
    images = tmp_path / "a" / "images"
    link = tmp_path / "a" / level
    below = Path("images/o/p.1/2026-10").relative_to(level)
    target = tmp_path / "outside" / link.name
    (target / below).mkdir(parents=True)
    (target / below / "x.jpg").write_bytes(b"private")
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target, target_is_directory=True)
    return images, link


@pytest.mark.parametrize("level", ["images", "images/o", "images/o/p.1"])
def test_a_linked_directory_level_is_never_entered_and_is_named_in_a_warning(
    tmp_path: Path, capture_logs: list[str], level: str
) -> None:
    images, link = _linked_tree(tmp_path, level)
    assert (images / "o" / "p.1" / "2026-10" / "x.jpg").read_bytes() == b"private"
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg", "2026-10/x.jpg"}, [images])
    assert found == {}
    assert missing == ["2026-10/x.jpg", "x.jpg"]
    assert ambiguous == 0
    warnings = [message for message in capture_logs if _UNREADABLE in message]
    assert len(warnings) == 1
    assert f"{link} " in warnings[0]
    assert "NotADirectoryError" in warnings[0]


def test_a_linked_directory_below_a_project_directory_is_never_entered(tmp_path: Path) -> None:
    images, _link = _linked_tree(tmp_path, "images/o/p.1/2026-10")
    (images / "o" / "p.1" / "y.jpg").write_bytes(b"y")
    found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg", "2026-10/x.jpg", "y.jpg"}, [images])
    assert found == {"y.jpg": images / "o" / "p.1" / "y.jpg"}
    assert missing == ["2026-10/x.jpg", "x.jpg"]
    assert ambiguous == 0


@pytest.mark.parametrize("below", ["", "2026-10"])
def test_a_linked_file_in_a_project_directory_is_not_found(tmp_path: Path, below: str) -> None:
    images = tmp_path / "a" / "images"
    directory = images / "o" / "p.1" / below
    directory.mkdir(parents=True)
    secret = tmp_path / "home" / "secret.txt"
    secret.parent.mkdir()
    secret.write_bytes(b"private")
    (directory / "evil.jpg").symlink_to(secret)
    # A link to a file of the same folder is no file either.
    (directory / "real.jpg").write_bytes(b"real")
    (directory / "alias.jpg").symlink_to(directory / "real.jpg")
    names = {"evil.jpg", "alias.jpg", "real.jpg"}
    found, missing, ambiguous = resolve_images_in_cache_folders(names, [images])
    assert found == {"real.jpg": directory / "real.jpg"}
    assert missing == ["alias.jpg", "evil.jpg"]
    assert ambiguous == 0


def test_a_real_file_is_not_lost_behind_a_link_of_the_same_name(tmp_path: Path) -> None:
    images = tmp_path / "a" / "images"
    project = images / "o" / "p.1"
    (project / "2026-10").mkdir(parents=True)
    (project / "2026-11").mkdir()
    (project / "2026-10" / "x.jpg").write_bytes(b"real")
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"private")
    # Among duplicates the search prefers the last path in name order: the link must not take that place.
    (project / "2026-11" / "x.jpg").symlink_to(secret)
    found, missing, _ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images])
    assert found == {"x.jpg": project / "2026-10" / "x.jpg"}
    assert missing == []


def test_a_symlinked_folder_root_stays_legal(tmp_path: Path) -> None:
    real = tmp_path / "disk" / "cache"
    (real / "images" / "o" / "p.1" / "2026-10").mkdir(parents=True)
    (real / "images" / "o" / "p.1" / "2026-10" / "x.jpg").write_bytes(b"x")
    root = tmp_path / "mnt-cache"
    root.symlink_to(real, target_is_directory=True)
    found, missing, _ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [root / "images"])
    assert found == {"x.jpg": root / "images" / "o" / "p.1" / "2026-10" / "x.jpg"}
    assert missing == []
    project = root / "images" / "o" / "p.1"
    assert resolve_images(["x.jpg"], [project], folder_roots=[root]) == ({"x.jpg": project / "2026-10" / "x.jpg"}, [])


@_NOT_ROOT
def test_an_unreadable_directory_below_a_project_directory_is_named_in_a_warning(
    tmp_path: Path, capture_logs: list[str]
) -> None:
    images = tmp_path / "a" / "images"
    for project, content in (("a.1", b"PROJECT-A"), ("b.2", b"PROJECT-B")):
        (images / "o" / project / "2026-10").mkdir(parents=True)
        (images / "o" / project / "2026-10" / "x.jpg").write_bytes(content)
    assert resolve_images_in_cache_folders({"x.jpg"}, [images]) == ({}, ["x.jpg"], 1)
    closed = images / "o" / "a.1" / "2026-10"
    closed.chmod(0o000)
    try:
        found, missing, ambiguous = resolve_images_in_cache_folders({"x.jpg"}, [images])
    finally:
        closed.chmod(0o755)
    warnings = [message for message in capture_logs if _UNREADABLE in message]
    assert len(warnings) == 1
    assert f"{closed} " in warnings[0]
    assert "PermissionError" in warnings[0]
    assert found == {"x.jpg": images / "o" / "b.2" / "2026-10" / "x.jpg"}
    assert missing == []
    assert ambiguous == 0


class TestSearchDirectoryInsideAFolder:
    """``resolve_images`` searches a directory of a shared cache folder by the folder rules."""

    @staticmethod
    def _project(tmp_path: Path) -> tuple[Path, Path, Path]:
        """Return the folder root, its project directory and a private file outside the folder."""
        root = tmp_path / "a"
        project = root / "images" / "%empty" / "proj.7"
        (project / "2026-10").mkdir(parents=True)
        secret = tmp_path / "home" / "id"
        secret.parent.mkdir()
        secret.write_bytes(b"private")
        return root, project, secret

    @pytest.mark.parametrize("name", ["b.jpg", "2026-10/b.jpg"])
    def test_a_linked_file_is_not_found(self, tmp_path: Path, name: str) -> None:
        root, project, secret = self._project(tmp_path)
        (project / "2026-10" / "b.jpg").symlink_to(secret)
        assert resolve_images([name], [project], folder_roots=[root]) == ({}, [name])
        # The same directory outside every folder is an ordinary search directory: links are followed.
        found, _missing = resolve_images([name], [project])
        assert found == {name: project / "2026-10" / "b.jpg"}

    @pytest.mark.parametrize("level", ["images", "images/%empty", "images/%empty/proj.7"])
    def test_a_linked_level_above_the_directory_is_refused_with_a_warning(
        self, tmp_path: Path, capture_logs: list[str], level: str
    ) -> None:
        root = tmp_path / "a"
        project = root / "images" / "%empty" / "proj.7"
        link = root / level
        target = tmp_path / "outside" / link.name
        holder = target / project.relative_to(link)
        holder.mkdir(parents=True)
        (holder / "x.jpg").write_bytes(b"private")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=True)
        assert (project / "x.jpg").read_bytes() == b"private"
        assert resolve_images(["x.jpg"], [project], folder_roots=[root]) == ({}, ["x.jpg"])
        warnings = [message for message in capture_logs if _UNREADABLE in message]
        assert len(warnings) == 1
        assert f"{project} " in warnings[0]
        assert "NotADirectoryError" in warnings[0]

    def test_a_directory_named_by_the_real_location_of_a_linked_root_is_guarded(self, tmp_path: Path) -> None:
        real = tmp_path / "disk" / "cache"
        project = real / "images" / "%empty" / "proj.7"
        project.mkdir(parents=True)
        secret = tmp_path / "secret"
        secret.write_bytes(b"private")
        (project / "b.jpg").symlink_to(secret)
        root = tmp_path / "mnt-cache"
        root.symlink_to(real, target_is_directory=True)
        assert resolve_images(["b.jpg"], [project.resolve()], folder_roots=[root]) == ({}, ["b.jpg"])

    @pytest.mark.parametrize("spelling", ["dot-dot", "relative"])
    def test_a_directory_written_with_dot_dot_or_relative_is_searched_by_the_folder_rules(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelling: str
    ) -> None:
        root, project, secret = self._project(tmp_path)
        (project / "x.jpg").write_bytes(b"x")
        (project / "b.jpg").symlink_to(secret)
        if spelling == "relative":
            monkeypatch.chdir(root)
            typed = Path("images") / "%empty" / "proj.7"
        else:
            typed = root / "images" / ".." / "images" / "%empty" / "proj.7"
        found, missing = resolve_images(["x.jpg", "b.jpg"], [typed], folder_roots=[root])
        # The found path is absolute and has no ``..``: it is read later the way it was checked.
        assert found == {"x.jpg": project / "x.jpg"}
        assert str(found["x.jpg"]) == str(project / "x.jpg")
        assert missing == ["b.jpg"]

    def test_a_missing_directory_is_skipped_without_a_warning(self, tmp_path: Path, capture_logs: list[str]) -> None:
        root = tmp_path / "a"
        root.mkdir()
        project = root / "images" / "%empty" / "proj.7"
        assert resolve_images(["x.jpg"], [project], folder_roots=[root]) == ({}, ["x.jpg"])
        assert capture_logs == []

    @_NOT_ROOT
    def test_a_directory_outside_the_folders_still_raises_when_it_cannot_be_read(self, tmp_path: Path) -> None:
        explicit = tmp_path / "d"
        explicit.mkdir()
        (explicit / "x.jpg").write_bytes(b"x")
        explicit.chmod(0o000)
        try:
            with pytest.raises(PermissionError):
                resolve_images(["x.jpg"], [explicit], folder_roots=[tmp_path / "a"])
        finally:
            explicit.chmod(0o755)
