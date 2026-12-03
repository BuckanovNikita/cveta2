"""Unit tests for cveta2/services/convert/common.py.

Coordinate conversion, image linking, search-dir resolution, CSV row
builders and split validation — everything the YOLO and COCO exporters
share.
"""

from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from cveta2.adapters.config.project import GlobalConfigAsPersonalError
from cveta2.adapters.files import materialization as convert
from cveta2.adapters.files.conversion import (
    LocalConversionFiles,
    _find_image_by_stem,
    _write_csv,
)
from cveta2.adapters.files.dataset import read_text_utf8, write_text_utf8
from cveta2.adapters.files.materialization import _link_or_copy
from cveta2.application.use_cases.convert.common import _SizeCache
from cveta2.composition.conversion import (
    _conversion_sources,
    convert_from_yolo,
    convert_to_coco,
    convert_to_yolo,
)
from cveta2.domain.configuration.models import MigrationRequired
from cveta2.domain.conversion import (
    CocoBox,
    PixelBox,
    YoloBox,
    _make_csv_row_base,
    _make_csv_row_box,
    _pixel_to_coco,
    _pixel_to_yolo,
    _require_positive_dimensions,
    _validate_splits,
    _yolo_to_pixel,
)
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.models import CSV_COLUMNS
from cveta2.interfaces.cli import CliApp
from cveta2.interfaces.commands.convert import run_convert
from tests.helpers import (
    csv_row,
    make_image,
    parse_cli_args,
    write_config_yaml,
    write_convert_csv,
    write_split_config_yaml,
)
from tests.legacy_layouts import (
    CURRENT_LAYOUTS,
    GLOBAL_AS_PERSONAL,
    ODD_KEYS_ONLY,
    OLD_LAYOUTS,
    TEAM,
    Layout,
    write_layout,
    write_team,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class TestCoordinateConversion:
    """Tests for pixel <-> YOLO coordinate conversion."""

    @pytest.mark.parametrize(
        ("result", "expected"),
        [
            (
                _pixel_to_yolo(PixelBox(100, 50, 200, 150), 400, 300),
                YoloBox(0.375, 1.0 / 3.0, 0.25, 1.0 / 3.0),
            ),
            (
                _yolo_to_pixel(YoloBox(0.5, 0.5, 0.5, 0.5), 640, 480),
                PixelBox(160.0, 120.0, 480.0, 360.0),
            ),
            (
                _pixel_to_coco(PixelBox(100, 50, 300, 250)),
                CocoBox(x=100, y=50, w=200, h=200),
            ),
        ],
    )
    def test_conversion_directions(
        self,
        result: tuple[float, ...],
        expected: tuple[float, ...],
    ) -> None:
        assert result == pytest.approx(expected)

    @given(
        coords=st.lists(st.integers(0, 4000), min_size=4, max_size=4),
        size=st.tuples(st.integers(1, 4000), st.integers(1, 4000)),
    )
    def test_pixel_yolo_roundtrip(self, coords: list[int], size: tuple[int, int]) -> None:
        """Pixel -> YOLO -> pixel recovers any box on any positive image size."""
        x1, x2 = sorted(coords[:2])
        y1, y2 = sorted(coords[2:])
        original = PixelBox(x1 / 4, y1 / 4, x2 / 4, y2 / 4)
        recovered = _yolo_to_pixel(_pixel_to_yolo(original, *size), *size)
        assert recovered == pytest.approx(original, abs=1e-6)

    @given(width=st.integers(-5, 5), height=st.integers(-5, 5))
    def test_dimensions_must_be_positive(self, width: int, height: int) -> None:
        """Any zero or negative side is rejected; 1-pixel sides are valid."""
        if width > 0 and height > 0:
            _require_positive_dimensions(width, height, "ok.jpg")
        else:
            with pytest.raises(Cveta2Error, match="некорректный размер"):
                _require_positive_dimensions(width, height, "bad.jpg")


class TestLinkOrCopy:
    """Tests for _link_or_copy file placement."""

    @pytest.mark.parametrize("mode", ["copy", "symlink", "hardlink"])
    def test_link_mode_places_file(self, tmp_path: Path, mode: str) -> None:
        """Destination sits two levels deep, so ``parents=True`` is load-bearing.

        The old destination was ``tmp_path/out/dst.txt`` — one missing
        level, which ``mkdir(parents=False)`` still creates.
        """
        src = tmp_path / "src.txt"
        src.write_text("hello")
        dst = tmp_path / "out" / "deep" / "dst.txt"
        _link_or_copy(src, dst, mode)
        assert dst.read_text() == "hello"
        if mode == "symlink":
            assert dst.is_symlink()
        if mode == "hardlink":
            assert src.stat().st_ino == dst.stat().st_ino

    def test_unknown_mode_rejected(self, tmp_path: Path) -> None:
        """An unrecognised link mode names itself in the error.

        Nothing exercised the ``else`` branch, so replacing its whole
        message with ``None`` was invisible.
        """
        src = tmp_path / "src.txt"
        src.write_text("hello")
        with pytest.raises(Cveta2Error, match="Неизвестный link-mode: 'teleport'"):
            _link_or_copy(src, tmp_path / "dst.txt", "teleport")

    def test_skip_existing(self, tmp_path: Path) -> None:
        src = tmp_path / "src.txt"
        src.write_text("new")
        dst = tmp_path / "dst.txt"
        dst.write_text("old")
        _link_or_copy(src, dst, "copy")
        assert dst.read_text() == "new"  # refreshed from the current source


class TestReflinkFallback:
    """Tests for fallback to plain copy when reflink fails."""

    @pytest.fixture(autouse=True)
    def _reset_warned_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(convert, "_reflink_warner", convert._OnceWarner())

    @staticmethod
    def _make_src(tmp_path: Path, name: str = "src.txt") -> Path:
        src = tmp_path / name
        src.write_text("hello")
        return src

    @pytest.mark.parametrize(
        ("mode", "patch_target"),
        [
            ("reflink", "reflink_copy.reflink"),
            ("auto", "reflink_copy.reflink_or_copy"),
        ],
    )
    def test_falls_back_to_copy_on_oserror(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
        mode: str,
        patch_target: str,
    ) -> None:
        def failing(_src: str, _dst: str) -> None:
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        monkeypatch.setattr(patch_target, failing)
        src = self._make_src(tmp_path)
        dst = tmp_path / "out" / "dst.txt"
        _link_or_copy(src, dst, mode)
        assert dst.read_text() == "hello"
        assert any("reflink недоступен" in m for m in capture_logs)

    def test_half_created_dst_removed_before_copy(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def failing_reflink(_src: str, dst: str) -> None:
            Path(dst).write_text("partial")
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        monkeypatch.setattr("reflink_copy.reflink", failing_reflink)
        src = self._make_src(tmp_path)
        dst = tmp_path / "out" / "dst.txt"
        _link_or_copy(src, dst, "reflink")
        assert dst.read_text() == "hello"

    def test_warning_emitted_once_for_multiple_files(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
    ) -> None:
        def failing_reflink(_src: str, _dst: str) -> None:
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        monkeypatch.setattr("reflink_copy.reflink", failing_reflink)
        for i in range(3):
            src = self._make_src(tmp_path, f"src{i}.txt")
            _link_or_copy(src, tmp_path / "out" / f"dst{i}.txt", "reflink")
        warnings = [m for m in capture_logs if "reflink недоступен" in m]
        assert len(warnings) == 1

    def test_reflink_success_no_warning(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capture_logs: list[str],
    ) -> None:
        def succeeding_reflink(src: str, dst: str) -> None:
            shutil.copy2(src, dst)

        monkeypatch.setattr("reflink_copy.reflink", succeeding_reflink)
        src = self._make_src(tmp_path)
        dst = tmp_path / "out" / "dst.txt"
        _link_or_copy(src, dst, "reflink")
        assert dst.read_text() == "hello"
        assert not capture_logs

    def test_auto_mode_real_library_no_warning(
        self,
        tmp_path: Path,
        capture_logs: list[str],
    ) -> None:
        src = self._make_src(tmp_path)
        dst = tmp_path / "out" / "dst.txt"
        _link_or_copy(src, dst, "auto")
        assert dst.read_text() == "hello"
        assert not capture_logs


class TestSizeCache:
    """Tests for _SizeCache image dimension caching."""

    @pytest.mark.parametrize(("read_all", "second"), [(False, (640, 480)), (True, (320, 240))])
    def test_read_all_controls_measurement(
        self,
        tmp_path: Path,
        read_all: bool,  # noqa: FBT001 - parametrized flag
        second: tuple[int, int],
    ) -> None:
        """Without read_all every call returns the first image's size."""
        img1 = make_image(tmp_path / "a.jpg", 640, 480)
        img2 = make_image(tmp_path / "b.jpg", 320, 240)

        cache = _SizeCache(read_all=read_all, files=LocalConversionFiles())
        assert cache.get(img1) == (640, 480)
        assert cache.get(img2) == second


class TestUtf8FileHelpers:
    """Tests for the locale-independent text read/write helpers."""

    def test_roundtrip_writes_utf8_bytes_and_keeps_newlines(self, tmp_path: Path) -> None:
        """Content is encoded as UTF-8 with untranslated line endings.

        Nothing ever read the raw bytes of a label file or dataset.yaml back,
        so the codec used to write them was unconstrained.
        """
        path = tmp_path / "t.txt"
        text = "кошка\nсобака\n"
        write_text_utf8(path, text)
        assert path.read_bytes() == text.encode("utf-8")
        assert read_text_utf8(path) == text


_NOT_ROOT = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
_UNREADABLE = "общего каталога кэша не читается"
_EXPORTS = pytest.mark.parametrize(
    "export", [pytest.param(convert_to_yolo, id="yolo"), pytest.param(convert_to_coco, id="coco")]
)


def _two_folders(tmp_path: Path, config_path: Path, **personal: object) -> tuple[Path, Path]:
    """Attach a global file that lists the shared cache folders ``a`` and ``b``; return the folders."""
    a, b = tmp_path / "a", tmp_path / "b"
    write_split_config_yaml(
        config_path, project_ids={"p": 1}, global_sections={"cache_folders": [str(a), str(b)]}, **personal
    )
    return a, b


def _image(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


class TestSharedCacheFolderSearch:
    """With shared cache folders, convert uses ``image_path``, then ``--image-dir``, then the folders."""

    def test_convert_uses_an_existing_image_path_first(self, tmp_path: Path, isolated_config_path: Path) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        elsewhere = _image(tmp_path / "elsewhere" / "1.jpg", b"from image_path")
        _image(a / "images" / "o" / "p.1" / "1.jpg", b"from the folder")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(elsewhere))])
        convert_to_yolo(csv, tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == elsewhere.read_bytes()

    @pytest.mark.parametrize(
        ("export", "train", "val"),
        [
            pytest.param(convert_to_yolo, "images/train/1.jpg", "images/val/1.jpg", id="yolo"),
            pytest.param(convert_to_coco, "train/1.jpg", "valid/1.jpg", id="coco"),
        ],
    )
    def test_convert_never_takes_an_image_path_inside_the_output(
        self, tmp_path: Path, isolated_config_path: Path, export: Callable[..., Path], train: str, val: str
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        out = tmp_path / "out"
        original = _image(tmp_path / "elsewhere" / "1.jpg", b"original")
        first = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(original))])
        export(first, out, link_mode="copy")
        original.unlink()
        previous = out / train
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="val", image_path=str(previous))])
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            export(csv, out, link_mode="symlink")
        assert previous.is_file()
        assert not previous.is_symlink()
        assert previous.read_bytes() == b"original"
        in_folder = _image(a / "images" / "o" / "p.1" / "1.jpg", b"from the folder")
        export(csv, out, link_mode="symlink")
        assert (out / val).resolve() == in_folder.resolve()
        assert (out / val).read_bytes() == b"from the folder"

    @pytest.mark.parametrize(
        ("export", "placed"),
        [
            pytest.param(convert_to_yolo, "images/train/1.jpg", id="yolo"),
            pytest.param(convert_to_coco, "train/1.jpg", id="coco"),
        ],
    )
    def test_convert_uses_image_path_when_no_folder_is_available(
        self, tmp_path: Path, isolated_config_path: Path, export: Callable[..., Path], placed: str
    ) -> None:
        _two_folders(tmp_path, isolated_config_path)
        elsewhere = _image(tmp_path / "elsewhere" / "1.jpg", b"from image_path")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(elsewhere))])
        export(csv, tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / placed).read_bytes() == b"from image_path"
        assert _conversion_sources(None) == ([], [], True)

    @pytest.mark.parametrize("first_row", ["relative", "missing"])
    def test_convert_skips_a_relative_or_missing_image_path_and_takes_the_first_existing_one(
        self, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch, first_row: str
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        monkeypatch.chdir(tmp_path)
        _image(tmp_path / "relative" / "1.jpg", b"at a relative image_path")
        skipped = {"relative": "relative/1.jpg", "missing": str(tmp_path / "gone" / "1.jpg")}[first_row]
        existing = _image(tmp_path / "elsewhere" / "1.jpg", b"first existing absolute image_path")
        _image(tmp_path / "later" / "1.jpg", b"second existing absolute image_path")
        _image(a / "images" / "o" / "p.1" / "1.jpg", b"from the folder")
        rows = [
            csv_row("1.jpg", split="train", image_path=skipped),
            csv_row("1.jpg", split="train", image_path=str(existing)),
            csv_row("1.jpg", split="train", image_path=str(tmp_path / "later" / "1.jpg")),
        ]
        convert_to_yolo(write_convert_csv(tmp_path, rows), tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == existing.read_bytes()

    def test_convert_searches_image_dir_then_folder_image_subtrees(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        d = tmp_path / "d"
        _image(d / "1.jpg", b"from --image-dir")
        _image(a / "images" / "o" / "p.1" / "1.jpg", b"from the folder")
        _image(b / "images" / "o" / "p.1" / "2.jpg", b"second")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train"), csv_row("2.jpg", split="train")])
        convert_to_yolo(csv, tmp_path / "out", image_dirs=[d], link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == (d / "1.jpg").read_bytes()
        assert (tmp_path / "out" / "images" / "train" / "2.jpg").exists()

    def test_convert_to_coco_searches_folder_image_subtrees(self, tmp_path: Path, isolated_config_path: Path) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        _image(a / "images" / "o" / "p.1" / "1.jpg", b"from the folder")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        convert_to_coco(csv, tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / "train" / "1.jpg").read_bytes() == b"from the folder"

    def test_convert_reports_a_name_in_two_project_directories_missing(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        for project in ("p.1", "q.2"):
            _image(a / "images" / "o" / project / "x.jpg", b"x")
        csv = write_convert_csv(tmp_path, [csv_row("x.jpg", split="train")])
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            convert_to_yolo(csv, tmp_path / "out")
        assert len([m for m in capture_logs if "нескольких каталогах проектов" in m]) == 1

    def test_convert_exports_a_project_renamed_in_cvat(self, tmp_path: Path, isolated_config_path: Path) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        _image(a / "images" / "o" / "old.1" / "1.jpg", b"old name")
        _image(a / "images" / "o" / "new.1" / "1.jpg", b"new name")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        convert_to_yolo(csv, tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == b"new name"

    def test_convert_with_unreadable_global_file_searches_only_image_dir(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
    ) -> None:
        legacy = tmp_path / "legacy"
        _two_folders(tmp_path, isolated_config_path, image_cache={"p": str(legacy)})
        isolated_config_path.with_name("config-projects.yaml").write_text("cvat: [\n", encoding="utf-8")
        d = tmp_path / "d"
        _image(d / "1.jpg", b"from --image-dir")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        convert_to_yolo(csv, tmp_path / "out", image_dirs=[d])
        assert len([m for m in capture_logs if "только в --image-dir" in m]) == 1
        assert _conversion_sources([d]) == ([d], [], False)

    @pytest.mark.parametrize(
        ("layout", "error"),
        [
            pytest.param(OLD_LAYOUTS["v0.1.0"], MigrationRequired, id="v0.1.0"),
            pytest.param(OLD_LAYOUTS["v0.13.0-attached"], MigrationRequired, id="v0.13.0-attached"),
            pytest.param(CURRENT_LAYOUTS["global-as-personal"], GlobalConfigAsPersonalError, id="global-as-personal"),
        ],
    )
    def test_conversion_sources_raises_for_an_old_personal_layout(
        self,
        tmp_path: Path,
        isolated_config_path: Path,
        capture_logs: list[str],
        layout: Layout,
        error: type[Exception],
    ) -> None:
        assert write_layout(tmp_path, layout) == isolated_config_path
        before = isolated_config_path.read_bytes()
        d = tmp_path / "d"
        _image(d / "1.jpg", b"from --image-dir")
        with pytest.raises(error):
            _conversion_sources([d])
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        with pytest.raises(error):
            convert_to_yolo(csv, tmp_path / "out", image_dirs=[d])
        assert not (tmp_path / "out").exists()
        assert isolated_config_path.read_bytes() == before
        assert [message for message in capture_logs if "только в --image-dir" in message] == []

    def test_convert_warns_once_for_a_missing_folder(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        a.mkdir()
        d = tmp_path / "d"
        _image(d / "1.jpg", b"from --image-dir")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        CliApp().run(["convert", "--to-yolo", "-d", str(csv), "-o", str(tmp_path / "out"), "--image-dir", str(d)])
        assert len([m for m in capture_logs if str(b) in m]) == 1

    def test_convert_from_yolo_appends_folder_image_subtrees(self, tmp_path: Path, isolated_config_path: Path) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        (tmp_path / "preds").mkdir()
        (tmp_path / "preds" / "img1.txt").write_text("0 0.5 0.5 0.3 0.4 0.95\n1 0.2 0.3 0.1 0.2 0.87\n")
        (tmp_path / "names.yaml").write_text(yaml.dump({"names": {0: "cat", 1: "dog"}}), encoding="utf-8")
        make_image(a / "images" / "o" / "p.1" / "img1.jpg")
        convert_from_yolo(tmp_path / "preds", tmp_path / "rows.csv", names_file=tmp_path / "names.yaml")
        assert len(pd.read_csv(tmp_path / "rows.csv")) == 2

    @pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root ignores permissions")
    def test_convert_from_yolo_warns_about_an_unreadable_organization_directory(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        (tmp_path / "preds").mkdir()
        (tmp_path / "preds" / "img1.txt").write_text("0 0.5 0.5 0.3 0.4 0.95\n")
        (tmp_path / "names.yaml").write_text(yaml.dump({"names": {0: "cat"}}), encoding="utf-8")
        make_image(a / "images" / "o" / "p.1" / "img1.jpg")
        closed = a / "images" / "closed"
        (closed / "q.2").mkdir(parents=True)
        closed.chmod(0o000)
        try:
            convert_from_yolo(tmp_path / "preds", tmp_path / "rows.csv", names_file=tmp_path / "names.yaml")
        finally:
            closed.chmod(0o755)
        warnings = [message for message in capture_logs if "общего каталога кэша не читается" in message]
        assert len(warnings) == 1
        assert f"{closed} " in warnings[0]
        assert len(pd.read_csv(tmp_path / "rows.csv")) == 1

    @_EXPORTS
    def test_convert_never_takes_an_image_path_swapped_for_a_link(
        self, tmp_path: Path, isolated_config_path: Path, export: Callable[..., Path]
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        private = _image(tmp_path / "home" / "config.yaml", b"password: private")
        in_folder = a / "images" / "o" / "p.1" / "1.jpg"
        in_folder.parent.mkdir(parents=True)
        in_folder.symlink_to(private)
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(in_folder))])
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            export(csv, tmp_path / "out", link_mode="copy")
        assert not (tmp_path / "out").exists()

    @pytest.mark.parametrize("level", ["images", "images/o", "images/o/p.1"])
    def test_convert_never_takes_an_image_path_below_a_linked_level(
        self, tmp_path: Path, isolated_config_path: Path, level: str
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        in_folder = a / "images" / "o" / "p.1" / "1.jpg"
        link = a / level
        target = tmp_path / "home" / link.name
        _image(target / in_folder.relative_to(link), b"private")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=True)
        assert in_folder.read_bytes() == b"private"
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(in_folder))])
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            convert_to_yolo(csv, tmp_path / "out", link_mode="copy")
        assert not (tmp_path / "out").exists()

    def test_convert_guards_an_image_path_named_by_the_real_location_of_a_linked_folder(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        real = tmp_path / "disk" / "cache"
        configured = tmp_path / "mnt-cache"
        write_split_config_yaml(
            isolated_config_path, project_ids={"p": 1}, global_sections={"cache_folders": [str(configured)]}
        )
        kept = _image(real / "images" / "o" / "p.1" / "1.jpg", b"real file")
        configured.symlink_to(real, target_is_directory=True)
        planted = real / "images" / "o" / "p.1" / "2.jpg"
        planted.symlink_to(_image(tmp_path / "home" / "secret", b"private"))
        rows = [
            csv_row("1.jpg", split="train", image_path=str(configured / "images" / "o" / "p.1" / "1.jpg")),
            csv_row("2.jpg", split="train", image_path=str(planted)),
        ]
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            convert_to_yolo(write_convert_csv(tmp_path, rows), tmp_path / "out", link_mode="copy")
        convert_to_yolo(write_convert_csv(tmp_path, rows[:1]), tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == kept.read_bytes()

    @_NOT_ROOT
    def test_convert_guards_an_image_path_in_a_folder_that_is_not_available(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        real = _image(a / "images" / "o" / "p.1" / "1.jpg", b"real file")
        planted = a / "images" / "o" / "p.1" / "2.jpg"
        planted.symlink_to(_image(tmp_path / "home" / "secret", b"private"))
        rows = [
            csv_row("1.jpg", split="train", image_path=str(real)),
            csv_row("2.jpg", split="train", image_path=str(planted)),
        ]
        # A folder that can be entered but not listed counts as unavailable, yet its files can still be opened.
        a.chmod(0o311)
        try:
            with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
                convert_to_yolo(write_convert_csv(tmp_path, rows), tmp_path / "out", link_mode="copy")
            convert_to_yolo(write_convert_csv(tmp_path, rows[:1]), tmp_path / "out", link_mode="copy")
        finally:
            a.chmod(0o755)
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == b"real file"

    @_NOT_ROOT
    def test_convert_goes_past_an_image_path_in_an_unreadable_directory_of_one_folder(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        closed = _image(a / "images" / "o" / "p.1" / "1.jpg", b"closed copy").parent
        _image(b / "images" / "o" / "p.1" / "1.jpg", b"readable copy")
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(closed / "1.jpg"))])
        closed.chmod(0o000)
        try:
            convert_to_yolo(csv, tmp_path / "out", link_mode="copy")
        finally:
            closed.chmod(0o755)
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == b"readable copy"
        warnings = [message for message in capture_logs if _UNREADABLE in message]
        assert len(warnings) == 1
        assert f"{closed} " in warnings[0]

    def test_convert_never_follows_a_link_in_an_image_dir_inside_a_folder(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        project = a / "images" / "o" / "p.1"
        project.mkdir(parents=True)
        (project / "1.jpg").symlink_to(_image(tmp_path / "home" / "secret", b"private"))
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            convert_to_yolo(csv, tmp_path / "out", image_dirs=[project], link_mode="copy")
        assert not (tmp_path / "out").exists()

    @pytest.mark.parametrize("spelling", ["dot-dot", "relative"])
    def test_convert_applies_the_folder_rules_to_an_image_dir_written_with_dot_dot_or_relative(
        self, tmp_path: Path, isolated_config_path: Path, monkeypatch: pytest.MonkeyPatch, spelling: str
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        project = a / "images" / "o" / "p.1"
        _image(project / "1.jpg", b"real file")
        (project / "2.jpg").symlink_to(_image(tmp_path / "home" / "secret", b"private"))
        if spelling == "relative":
            monkeypatch.chdir(a)
            typed = Path("images") / "o" / "p.1"
        else:
            typed = a / "images" / ".." / "images" / "o" / "p.1"
        rows = [csv_row("1.jpg", split="train"), csv_row("2.jpg", split="train")]
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            convert_to_yolo(write_convert_csv(tmp_path, rows), tmp_path / "out", image_dirs=[typed], link_mode="copy")
        convert_to_yolo(write_convert_csv(tmp_path, rows[:1]), tmp_path / "out", image_dirs=[typed], link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == b"real file"

    def test_convert_never_takes_an_image_path_written_with_dot_dot_inside_a_folder(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        _image(a / "images" / "o" / "p.1" / "1.jpg", b"from the folder")
        # Read as written, the path leaves the folder through the link and comes back to another file.
        _image(tmp_path / "home" / "o" / "p.1" / "1.jpg", b"private")
        (tmp_path / "home" / "sub").mkdir()
        (a / "images" / "link").symlink_to(tmp_path / "home" / "sub", target_is_directory=True)
        written = a / "images" / "link" / ".." / "o" / "p.1" / "1.jpg"
        assert written.read_bytes() == b"private"
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train", image_path=str(written))])
        convert_to_yolo(csv, tmp_path / "out", link_mode="copy")
        assert (tmp_path / "out" / "images" / "train" / "1.jpg").read_bytes() == b"from the folder"

    def _predictions(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        """Write one prediction for ``img1`` and its class names; return the input, the CSV and the names file."""
        (tmp_path / "preds").mkdir()
        (tmp_path / "preds" / "img1.txt").write_text("0 0.5 0.5 0.3 0.4 0.95\n")
        (tmp_path / "names.yaml").write_text(yaml.dump({"names": {0: "cat"}}), encoding="utf-8")
        return tmp_path / "preds", tmp_path / "rows.csv", tmp_path / "names.yaml"

    @_NOT_ROOT
    @pytest.mark.parametrize("closed_name", ["images/o/a-closed.2", "images"])
    def test_convert_from_yolo_warns_about_an_unreadable_directory_and_goes_on(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str], closed_name: str
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        preds, rows, names = self._predictions(tmp_path)
        # The closed directory is looked at before the one that holds the image.
        closed = a / closed_name
        closed.mkdir(parents=True)
        holder = a if closed_name != "images" else b
        make_image(holder / "images" / "o" / "p.1" / "img1.jpg")
        b.mkdir(exist_ok=True)
        closed.chmod(0o000)
        try:
            convert_from_yolo(preds, rows, names_file=names)
        finally:
            closed.chmod(0o755)
        warnings = [message for message in capture_logs if _UNREADABLE in message]
        assert len(warnings) == 1
        assert f"{closed} " in warnings[0]
        assert "PermissionError" in warnings[0]
        assert len(pd.read_csv(rows)) == 1

    @_NOT_ROOT
    def test_convert_from_yolo_reports_a_closed_subdirectory_of_a_project_directory_once(
        self, tmp_path: Path, isolated_config_path: Path, capture_logs: list[str]
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        b.mkdir()
        preds, rows, names = self._predictions(tmp_path)
        (preds / "img2.txt").write_text("0 0.5 0.5 0.3 0.4 0.95\n")
        # The lookup also tries the images subdirectory of every project directory, for each prediction file.
        closed = a / "images" / "o" / "p.1" / "images"
        closed.mkdir(parents=True)
        for name in ("img1.jpg", "img2.jpg"):
            make_image(a / "images" / "o" / "q.2" / name)
        closed.chmod(0o000)
        try:
            convert_from_yolo(preds, rows, names_file=names)
        finally:
            closed.chmod(0o755)
        warnings = [message for message in capture_logs if _UNREADABLE in message]
        assert len(warnings) == 1
        assert f"{closed} " in warnings[0]
        assert len(pd.read_csv(rows)) == 2

    @pytest.mark.parametrize("linked", ["file", "images", "images/o", "images/o/p.1"])
    def test_convert_from_yolo_never_takes_an_image_through_a_link_in_a_folder(
        self, tmp_path: Path, isolated_config_path: Path, linked: str
    ) -> None:
        a, b = _two_folders(tmp_path, isolated_config_path)
        preds, rows, names = self._predictions(tmp_path)
        in_folder = a / "images" / "o" / "p.1" / "img1.jpg"
        if linked == "file":
            private = tmp_path / "home" / "private.jpg"
            make_image(private)
            in_folder.parent.mkdir(parents=True)
            in_folder.symlink_to(private)
        else:
            link = a / linked
            target = tmp_path / "home" / link.name
            make_image(target / in_folder.relative_to(link))
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target, target_is_directory=True)
        assert in_folder.is_file()
        with pytest.raises(Cveta2Error, match="не найдены изображения для 1 файлов"):
            convert_from_yolo(preds, rows, names_file=names)
        assert not rows.exists()
        # The real file of the next folder is the one that is read: its size is in the row.
        make_image(b / "images" / "o" / "p.1" / "img1.jpg", width=320, height=200)
        convert_from_yolo(preds, rows, names_file=names)
        assert pd.read_csv(rows)[["image_width", "image_height"]].to_numpy().tolist() == [[320, 200]]

    def test_personal_image_cache_is_not_searched_with_folders(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        legacy = tmp_path / "legacy"
        a, b = _two_folders(tmp_path, isolated_config_path, image_cache={"p": str(legacy)})
        a.mkdir()
        b.mkdir()
        _image(legacy / "1.jpg", b"personal")
        assert _conversion_sources(None) == ([], [a / "images", b / "images"], True)
        csv = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
        with pytest.raises(Cveta2Error, match="не найдено 1 изображений"):
            convert_to_yolo(csv, tmp_path / "out")

    def test_global_file_without_folders_searches_explicit_directories(
        self, tmp_path: Path, isolated_config_path: Path
    ) -> None:
        legacy = tmp_path / "legacy"
        write_split_config_yaml(isolated_config_path, project_ids={"p": 1}, image_cache={"p": str(legacy)})
        assert _conversion_sources([tmp_path / "d"]) == ([tmp_path / "d"], [], False)


class TestFindImageByStem:
    """Tests for the search order of ``_find_image_by_stem``."""

    @pytest.mark.parametrize(
        ("images", "dirs", "subdirs", "expected"),
        [
            pytest.param(["a.jpg", "images/a.jpg"], ["."], ["images"], "a.jpg", id="flat-first"),
            pytest.param(["a.png", "a.jpg"], ["."], [], "a.jpg", id="extension-order"),
            pytest.param(
                ["first/a.jpg", "second/a.jpg"],
                ["first", "second"],
                [],
                "first/a.jpg",
                id="dir-order",
            ),
            pytest.param(["real/a.jpg"], ["gone", "real"], [], "real/a.jpg", id="missing-dir"),
            pytest.param(["images/a.png"], ["."], ["images"], "images/a.png", id="subdir"),
            pytest.param(
                ["images/a.jpg"],
                ["."],
                ["gone", "images"],
                "images/a.jpg",
                id="missing-subdir",
            ),
            pytest.param([], ["."], ["images"], None, id="no-match"),
        ],
    )
    def test_search_order(
        self,
        tmp_path: Path,
        images: list[str],
        dirs: list[str],
        subdirs: list[str],
        expected: str | None,
    ) -> None:
        """Flat hits, then subdirs; earlier dirs and extensions win; gaps skip."""
        for image in images:
            make_image(tmp_path / image)
        found = _find_image_by_stem("a", [tmp_path / d for d in dirs], subdirs=subdirs or None)
        assert found == (None if expected is None else tmp_path / expected)


def _yolo_row(shape: str, *, split: str, frame_id: int) -> dict[str, object]:
    """Return the full expected row with YOLO provenance constants."""
    expected: dict[str, object] = dict.fromkeys(CSV_COLUMNS, None)
    expected.update(
        image_name="img.jpg",
        image_width=640,
        image_height=480,
        instance_shape=shape,
        task_id=0,
        task_name="yolo",
        job_stage="",
        job_state="",
        task_updated_date="",
        created_by_username="",
        frame_id=frame_id,
        split=split,
        subset="",
        source="yolo",
        attributes="{}",
    )
    return expected


class TestCsvRowBuilders:
    """Tests for the row dicts stamped on every YOLO-imported annotation."""

    def test_base_row_stamps_yolo_provenance(self) -> None:
        """The full row dict is pinned, constants included."""
        row = _make_csv_row_base("none", "img.jpg", (640, 480), split="train", frame_id=7)
        assert row == _yolo_row("none", split="train", frame_id=7)

    def test_box_row_rounds_coordinates_to_two_decimals(self) -> None:
        """Coordinates with more than two decimals pin the rounding precision."""
        row = _make_csv_row_box(
            image_name="img.jpg",
            img_w=640,
            img_h=480,
            label="cat",
            x_tl=12.3456,
            y_tl=34.5678,
            x_br=56.7891,
            y_br=78.9123,
            split="val",
            frame_id=3,
            annotation_id=9,
            confidence=0.5,
        )
        assert row == {
            **_yolo_row("box", split="val", frame_id=3),
            "instance_label": "cat",
            "bbox_x_tl": 12.35,
            "bbox_y_tl": 34.57,
            "bbox_x_br": 56.79,
            "bbox_y_br": 78.91,
            "occluded": False,
            "z_order": 0,
            "rotation": 0.0,
            "annotation_id": 9,
            "confidence": 0.5,
        }


class TestWriteCsv:
    """Tests for the CSV writer shared by both from-YOLO modes."""

    def test_empty_rows_still_write_the_header(self, tmp_path: Path) -> None:
        """A run that produced no rows writes a headers-only CSV.

        Without the explicit ``columns`` the frame would have no columns at
        all and the file would be unreadable; nothing covered that path, nor
        an output path whose parent chain does not exist yet.
        """
        out = tmp_path / "a" / "b" / "out.csv"
        _write_csv([], out)
        df = pd.read_csv(out)
        assert list(df.columns) == list(CSV_COLUMNS)
        assert len(df) == 0

    def test_dataframe_index_is_not_written(self, tmp_path: Path) -> None:
        """No extra index column leaks into the CSV."""
        out = tmp_path / "out.csv"
        row = _make_csv_row_base("none", "a.jpg", (10, 20), split=None, frame_id=0)
        _write_csv([row], out)
        assert list(pd.read_csv(out).columns) == list(CSV_COLUMNS)


class TestValidateSplits:
    """Tests for the split-completeness guard."""

    def test_empty_string_split_is_rejected(self) -> None:
        """A literal empty split is as invalid as a missing one.

        ``pd.read_csv`` turns empty fields into NaN, so no CSV-driven test can
        reach the ``== ""`` half of the condition - only a direct call can.
        """
        df = pd.DataFrame(
            [
                {"image_name": "a.jpg", "split": ""},
                {"image_name": "b.jpg", "split": "train"},
            ]
        )
        with pytest.raises(Cveta2Error, match=r"у 1 изображений не задан split\. Примеры: a\.jpg"):
            _validate_splits(df)


def test_run_convert_missing_split_exits(tmp_path: Path) -> None:
    """A conversion-logic error propagates to the CLI boundary."""
    rows = [csv_row("test.jpg", label="cat", split="train")]
    rows[0]["split"] = None
    csv_path = write_convert_csv(tmp_path, rows)

    args = parse_cli_args(
        "convert",
        "--to-yolo",
        "-d",
        str(csv_path),
        "-o",
        str(tmp_path / "yolo_out"),
        "--link-mode",
        "copy",
    )

    with pytest.raises(Cveta2Error, match="не задан split"):
        run_convert(args)


@pytest.mark.parametrize("direction", ["--to-yolo", "--to-coco"])
def test_convert_with_a_missing_image_exits_with_an_error(tmp_path: Path, direction: str) -> None:
    """The command fails instead of exiting 0 with a dataset that names absent files."""
    images = tmp_path / "images"
    images.mkdir()
    csv_path = write_convert_csv(tmp_path, [csv_row("ghost.jpg", label="cat", split="train")])
    output = tmp_path / "out"
    argv = ["convert", direction, "-d", str(csv_path), "-o", str(output), "--image-dir", str(images)]

    with pytest.raises(SystemExit) as exited:
        CliApp().run(argv)

    # A message as the exit code is what makes the process status 1.
    assert "не найдено 1 изображений: ghost.jpg" in str(exited.value.code)
    assert not output.exists()


_UPGRADE = "Personal configuration needs an upgrade. Run cveta2 setup."
_SECTIONS = "Invalid personal configuration sections. Run cveta2 setup."
_GLOBAL_AS_PERSONAL = "A global configuration was supplied as the personal file. Check CVETA2_CONFIG."
_ODD_KEY = "Configuration mapping keys must be unique strings: {personal}, {position}"
# Personal files the command refuses before it looks for images, with the message it exits with.
_REFUSED_PERSONAL_FILES: dict[str, tuple[Layout, str]] = {
    **{name: (layout, _UPGRADE) for name, layout in OLD_LAYOUTS.items()},
    **{
        name: (CURRENT_LAYOUTS[name], _UPGRADE)
        for name in ("v0.16-attached", "v0.17-attached", "standalone-connection-only", "v0.15.1-empty-host")
    },
    "v0.17-unknown-key": (CURRENT_LAYOUTS["v0.17-unknown-key"], _UPGRADE),
    "schema-2-project-config": (CURRENT_LAYOUTS["schema-2-project-config"], _SECTIONS),
    "versioned-duplicate-key": (
        CURRENT_LAYOUTS["versioned-duplicate-key"],
        _ODD_KEY.format(personal="{personal}", position="line 4, column 1"),
    ),
    **{
        name: (CURRENT_LAYOUTS[name], _ODD_KEY.format(personal="{personal}", position=position))
        for name, position in ODD_KEYS_ONLY.items()
    },
    **{name: (CURRENT_LAYOUTS[name], _GLOBAL_AS_PERSONAL) for name in GLOBAL_AS_PERSONAL},
    "unparsable": (
        Layout("cvat: [\n"),
        "Cannot read configuration {personal}: ParserError, line 2, column 1",
    ),
    "schema-2-image-cache": (
        Layout(
            "schema_version: 2\nglobal_config: sentinel-team.yaml\ncvat: {username: a}\n"
            "image_cache: {main: /sentinel-root/images}\n",
            TEAM,
        ),
        _SECTIONS,
    ),
    "schema-2-cache": (
        Layout(
            "schema_version: 2\nglobal_config: sentinel-team.yaml\ncvat: {username: a}\n"
            "cache: {images_root: /sentinel-root/images, tasks_root: /sentinel-root/tasks}\n",
            TEAM,
        ),
        _SECTIONS,
    ),
}


def test_every_released_personal_layout_has_a_convert_outcome() -> None:
    assert set(OLD_LAYOUTS) | set(CURRENT_LAYOUTS) <= set(_REFUSED_PERSONAL_FILES)


@pytest.mark.parametrize(("layout", "message"), _REFUSED_PERSONAL_FILES.values(), ids=list(_REFUSED_PERSONAL_FILES))
def test_convert_refuses_a_personal_file_it_cannot_use(
    tmp_path: Path, isolated_config_path: Path, capture_logs: list[str], layout: Layout, message: str
) -> None:
    """An old or malformed personal file stops the command before any image is looked up."""
    personal = write_layout(tmp_path, layout)
    assert personal == isolated_config_path
    before = personal.read_bytes()
    images = tmp_path / "d"
    make_image(images / "1.jpg")
    csv_path = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
    output = tmp_path / "out"
    argv = ["convert", "--to-yolo", "-d", str(csv_path), "-o", str(output), "--image-dir", str(images)]

    with pytest.raises(SystemExit) as exited:
        CliApp().run(argv)

    assert exited.value.code == message.format(personal=personal)
    assert capture_logs == []
    assert not output.exists()
    assert personal.read_bytes() == before


def _no_personal_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del tmp_path, monkeypatch


def _global_file_without_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del monkeypatch
    write_split_config_yaml(tmp_path / "config.yaml", project_ids={"p": 1})


def _selected_global_file_without_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(write_team(tmp_path)))


def _missing_global_reference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del monkeypatch
    write_config_yaml(
        tmp_path / "config.yaml", schema_version=2, global_config=str(tmp_path / "gone.yaml"), cvat={"username": "a"}
    )


def _missing_selected_global_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVETA2_GLOBAL_CONFIG", str(tmp_path / "gone.yaml"))


def _invalid_global_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del monkeypatch
    write_split_config_yaml(tmp_path / "config.yaml", project_ids={"p": 1})
    global_file = tmp_path / "config-projects.yaml"
    global_file.write_text(global_file.read_text(encoding="utf-8") + "extra: 1\n", encoding="utf-8")


_UNREADABLE_GLOBAL = "Общая конфигурация не читается (ConfigurationError) — изображения ищутся только в --image-dir."


@pytest.mark.parametrize(
    ("configure", "warnings"),
    [
        pytest.param(_no_personal_file, [], id="no-personal-file"),
        pytest.param(_global_file_without_folders, [], id="global-file-without-folders"),
        pytest.param(_selected_global_file_without_folders, [], id="selected-global-file-without-folders"),
        pytest.param(_missing_global_reference, [_UNREADABLE_GLOBAL], id="missing-global-reference"),
        pytest.param(_missing_selected_global_file, [_UNREADABLE_GLOBAL], id="missing-selected-global-file"),
        pytest.param(_invalid_global_file, [_UNREADABLE_GLOBAL], id="invalid-global-file"),
    ],
)
@pytest.mark.usefixtures("isolated_config_path")
def test_convert_without_cache_folders_takes_images_from_image_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capture_logs: list[str],
    configure: Callable[[Path, pytest.MonkeyPatch], None],
    warnings: list[str],
) -> None:
    """Without shared cache folders only ``--image-dir`` is searched, whatever else the files hold."""
    configure(tmp_path, monkeypatch)
    images = tmp_path / "d"
    _image(images / "1.jpg", b"from --image-dir")
    csv_path = write_convert_csv(tmp_path, [csv_row("1.jpg", split="train")])
    output = tmp_path / "out"
    argv = ["convert", "--to-yolo", "-d", str(csv_path), "-o", str(output), "--image-dir", str(images)]
    argv += ["--link-mode", "copy"]

    CliApp().run(argv)

    assert (output / "images" / "train" / "1.jpg").read_bytes() == b"from --image-dir"
    assert capture_logs == warnings
