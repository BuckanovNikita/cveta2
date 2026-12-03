"""Effects remain external and lexical input and cleanup are explicit."""

import json
import os
from io import BytesIO
from pathlib import Path
from typing import IO, override

import pandas as pd
import pytest
from PIL import Image, UnidentifiedImageError

from cveta2.adapters.files.image_headers import read_image_header
from cveta2.adapters.files.media import inspect_images
from cveta2.adapters.files.verification import read_csv_bytes, report_dict, write_report
from cveta2.composition.verification import verify_dataframe
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.verification.models import DatasetInputError, ValidationOptions
from cveta2.domain.verification.validation import validate_dataframe


def row(path: str = "a.jpg", right: int = 10) -> dict[str, object]:
    return {
        "image_name": "a.jpg",
        "image_path": path,
        "instance_label": "001",
        "split": "train",
        "bbox_x_tl": 0,
        "bbox_y_tl": 0,
        "bbox_x_br": right,
        "bbox_y_br": 10,
        "image_width": 20,
        "image_height": 30,
    }


class ImageWithProtectedPixels(BytesIO):
    """Allow seeking across image data and detect attempts to read it."""

    def __init__(self, data: bytes, start: int, end: int) -> None:
        """Protect the half-open payload range in the fixture."""
        super().__init__(data)
        self.payload_start = start
        self.payload_end = end

    @override
    def read(self, size: int | None = -1) -> bytes:
        start = self.tell()
        end = len(self.getbuffer()) if size is None or size < 0 else start + size
        assert size == 0 or end <= self.payload_start or start >= self.payload_end
        return super().read(size)


@pytest.mark.parametrize("image_format", ["PNG", "WEBP", "AVIF"])
def test_image_header_skips_pixel_payload(image_format: str) -> None:
    stream = BytesIO()
    image = Image.new("RGB", (40, 20))
    exif = image.getexif()
    exif[274] = 6
    image.save(stream, format=image_format, **({"exif": exif} if image_format != "AVIF" else {}))
    data = stream.getvalue()
    if image_format == "PNG":
        # Move eXIf after IDAT to exercise the metadata lookup across the pixel payload.
        chunk = data.index(b"eXIf") - 4
        chunk_end = chunk + 12 + int.from_bytes(data[chunk : chunk + 4])
        iend = data.index(b"IEND") - 4
        data = data[:chunk] + data[chunk_end:iend] + data[chunk:chunk_end] + data[iend:]
        payload = data.index(b"IDAT") + 4
        length = int.from_bytes(data[payload - 8 : payload - 4])
    elif image_format == "WEBP":
        chunk = data.index(b"VP8 ")
        payload = chunk + 8
        length = int.from_bytes(data[chunk + 4 : payload], "little")
    else:
        payload = data.index(b"mdat") + 4
        length = len(data) - payload

    with ImageWithProtectedPixels(data, payload, payload + length) as protected:
        assert read_image_header(protected) == (((40, 20) if image_format == "AVIF" else (20, 40)), image_format)


def test_avif_header_uses_primary_image_rotation() -> None:
    stream = BytesIO()
    image = Image.new("RGB", (40, 20))
    exif = image.getexif()
    exif[274] = 6
    image.save(stream, format="AVIF", exif=exif)

    assert read_image_header(stream) == ((20, 40), "AVIF")


def test_avif_can_inspect_metadata_after_early_pixel_payload() -> None:
    stream = BytesIO()
    Image.new("RGB", (40, 20)).save(stream, format="AVIF")
    data = stream.getvalue()
    ftyp_end = int.from_bytes(data[:4])
    media_box = data.index(b"mdat") - 4
    metadata = bytearray(data[ftyp_end:media_box])
    offset = metadata.index(b"iloc") + 18
    assert int.from_bytes(metadata[offset : offset + 4]) == media_box + 8
    pixel_start = ftyp_end + 8
    metadata[offset : offset + 4] = pixel_start.to_bytes(4)
    relocated = data[:ftyp_end] + data[media_box:] + metadata
    with Image.open(BytesIO(relocated)) as decoded:
        decoded.load()
        assert decoded.size == (40, 20)

    with ImageWithProtectedPixels(relocated, pixel_start, len(relocated) - len(metadata)) as protected:
        assert read_image_header(protected) == ((40, 20), "AVIF")


def test_avif_header_requires_dimensions_of_the_primary_item() -> None:
    stream = BytesIO()
    Image.new("RGB", (40, 20)).save(stream, format="AVIF")
    data = bytearray(stream.getvalue())
    primary = data.index(b"pitm") + 8
    data[primary : primary + 2] = b"\x7f\xff"

    with pytest.raises(UnidentifiedImageError):
        read_image_header(BytesIO(data))


def test_tiff_header_applies_orientation_once() -> None:
    stream = BytesIO()
    image = Image.new("RGB", (40, 20))
    exif = image.getexif()
    exif[274] = 6
    image.save(stream, format="TIFF", exif=exif)

    assert read_image_header(stream) == ((20, 40), "TIFF")


def test_webp_canvas_without_a_frame_header_is_unreadable() -> None:
    stream = BytesIO()
    image = Image.new("RGB", (40, 20))
    exif = image.getexif()
    exif[274] = 6
    image.save(stream, format="WEBP", exif=exif)
    canvas = stream.getvalue()[:30]
    assert canvas[12:16] == b"VP8X"

    with pytest.raises(UnidentifiedImageError):
        read_image_header(BytesIO(canvas))


@pytest.mark.parametrize("image_format", ["PNG", "WEBP"])
def test_malformed_exif_becomes_an_image_finding(image_format: str, tmp_path: Path) -> None:
    path = tmp_path / f"a.{image_format.lower()}"
    Image.new("RGB", (40, 20)).save(path, exif=b"Exif\0\0II*\0")
    frame = pd.DataFrame([row(str(path)) | {"image_name": path.name}])

    inspected = inspect_images(
        frame, profile="clearml-yolo", options=ValidationOptions(check_images=True), read_image=read_image_header
    )

    assert [issue.code for issue in inspected.rows[0].issues] == ["media_unreadable"]


@pytest.mark.parametrize("label", ["001", "NA", "None", "null", "1.0", "label\nnext"])
def test_csv_snapshot_preserves_literal_cells(label: str) -> None:
    text = f'image_name,instance_label\na.jpg,"{label}"\n'
    frame = read_csv_bytes(text.encode())
    assert frame.iloc[0]["instance_label"] == label


@pytest.mark.parametrize(
    "text",
    ["a,a\n1,2\n", ",a\nx,y\n", "a,b\n1\n", "a,b\n1,2,3\n", 'a,b\n"unclosed,2\n', ""],
)
def test_ambiguous_csv_snapshot_raises_library_error(text: str) -> None:
    with pytest.raises(Cveta2Error):
        read_csv_bytes(text.encode())


def test_clipping_requires_explicit_cleanup_and_preserves_input(tmp_path: Path) -> None:
    frame = pd.DataFrame([row(right=21)])
    original = frame.copy(deep=True)
    result = verify_dataframe(frame, profile="clearml-yolo", options=ValidationOptions(emit_warnings=False))
    assert result.is_valid
    assert result.requires_cleanup
    assert report_dict(result)["requires_cleanup"] is True
    pd.testing.assert_frame_equal(frame, original)
    write_report(result, tmp_path / "report")
    assert not (tmp_path / "report" / "clean.csv").exists()
    write_report(result, tmp_path / "cleaned", cleanup=True)
    assert (tmp_path / "cleaned" / "clean.csv").exists()
    with pytest.raises(FileExistsError):
        write_report(result, tmp_path / "report")


def test_structural_errors_cannot_be_cleaned_away(tmp_path: Path) -> None:
    result = validate_dataframe(pd.DataFrame({"image_name": ["a.jpg"]}))
    with pytest.raises(DatasetInputError, match="Structural"):
        write_report(result, tmp_path / "output", cleanup=True)
    assert not (tmp_path / "output").exists()


def test_decode_cache_and_orientation_facts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exif = Image.Exif()
    exif[274] = 6
    image_path = tmp_path / "a.jpg"
    Image.new("RGB", (30, 20)).save(image_path, exif=exif)
    alias = tmp_path / "alias.jpg"
    alias.symlink_to(image_path)
    actual_open = Image.open
    opened: list[object] = []

    def counted_open(path: Path) -> Image.Image:
        opened.append(path)
        return actual_open(path)

    monkeypatch.setattr(Image, "open", counted_open)
    frame = pd.DataFrame([row(str(image_path)), row(str(alias))])
    facts = inspect_images(frame, profile="clearml-yolo", options=ValidationOptions(check_images=True))
    assert opened == [image_path]
    assert [fact.size for fact in facts.rows] == [(20, 30), (20, 30)]
    assert [fact.image_format for fact in facts.rows] == ["JPEG", "JPEG"]
    assert facts.rows[1].canonical_path == str(image_path)


def test_inspection_disabled_still_supplies_identity_without_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_open(path: Path) -> Image.Image:
        pytest.fail(f"Unexpected decode {path}")

    monkeypatch.setattr(Image, "open", fail_open)
    facts = inspect_images(
        pd.DataFrame([row("./a.jpg")]),
        profile="clearml-yolo",
        options=ValidationOptions(base_dir=tmp_path),
    )
    assert facts.rows[0].canonical_path == str(tmp_path / "a.jpg")
    assert facts.rows[0].size is None


def test_pure_validation_never_resolves_filesystem_or_emits_warnings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_resolve(path: Path, *, strict: bool = False) -> Path:
        pytest.fail(f"Unexpected filesystem resolution {path} strict={strict}")

    monkeypatch.setattr(Path, "resolve", fail_resolve)
    result = validate_dataframe(pd.DataFrame([row()]), profile="clearml-yolo")
    assert result.is_valid


@pytest.mark.parametrize("uri", ["https://example.org/a.jpg", "s3://bucket/a.jpg", "file:///a.jpg"])
def test_remote_media_is_reported_without_network(uri: str) -> None:
    facts = inspect_images(
        pd.DataFrame([row(uri)]),
        profile="clearml-yolo",
        options=ValidationOptions(check_images=True),
    )
    assert facts.rows[0].canonical_path is None
    assert {issue.code for issue in facts.rows[0].issues} == {
        "invalid_local_path",
        "media_unreadable",
    }


def test_missing_and_corrupt_files_report_each_original_position(
    tmp_path: Path,
) -> None:
    (tmp_path / "bad.jpg").write_bytes(b"not an image")
    frame = pd.DataFrame(
        [
            {"image_name": "missing.jpg"},
            {"image_name": "bad.jpg"},
            {"image_name": "bad.jpg"},
        ],
        index=[7, 7, 99],
    )
    facts = inspect_images(
        frame,
        profile="clearml-yolo",
        options=ValidationOptions(check_images=True, image_root=tmp_path),
    )
    assert [(fact.row_position, fact.issues[0].code) for fact in facts.rows] == [
        (0, "media_missing"),
        (1, "media_unreadable"),
        (2, "media_unreadable"),
    ]


def test_truncated_jpeg_is_decoded_and_rejected(tmp_path: Path) -> None:
    path = tmp_path / "a.jpg"
    Image.new("RGB", (30, 40)).save(path)
    path.write_bytes(path.read_bytes()[:-20])
    facts = inspect_images(
        pd.DataFrame([row(str(path))]),
        profile="clearml-yolo",
        options=ValidationOptions(check_images=True),
    )
    assert facts.rows[0].size is None
    assert facts.rows[0].issues[0].code == "media_unreadable"


def test_deleted_cveta_rows_do_not_decode_missing_images(tmp_path: Path) -> None:
    frame = pd.DataFrame([{**row(str(tmp_path / "a.jpg")), "instance_shape": "deleted"}])
    facts = inspect_images(frame, profile="cveta2", options=ValidationOptions(check_images=True))
    assert not facts.rows[0].issues
    assert facts.rows[0].size is None


def test_requested_media_checks_without_facts_cannot_pass() -> None:
    result = validate_dataframe(
        pd.DataFrame([row()]),
        profile="clearml-yolo",
        options=ValidationOptions(check_images=True),
    )
    assert not result.is_valid
    assert any(issue.code == "media_uninspected" for issue in result.issues)


def test_nul_path_is_a_positional_finding() -> None:
    facts = inspect_images(
        pd.DataFrame([row("invalid\x00.jpg")]),
        profile="clearml-yolo",
        options=ValidationOptions(check_images=True),
    )
    assert any(issue.code == "invalid_local_path" for issue in facts.rows[0].issues)


def test_broken_report_keeps_original_rows_and_collision_free_metadata(
    tmp_path: Path,
) -> None:
    frame = pd.DataFrame([{**row(right=0), "__validator_row_position": "keep"}])
    result = verify_dataframe(frame, profile="clearml-yolo", options=ValidationOptions(emit_warnings=False))
    write_report(result, tmp_path / "report", cleanup=True)
    broken = pd.read_csv(tmp_path / "report" / "broken.csv", keep_default_na=False)
    assert broken.iloc[0]["__validator_row_position"] == "keep"
    assert broken.iloc[0]["__validator_row_position_"] == 0
    assert broken.iloc[0]["bbox_x_br"] == 0


def test_explicit_cleanup_requires_destination_before_reading(tmp_path: Path) -> None:
    from cveta2.composition.verification import verify

    with pytest.raises(DatasetInputError, match=r"destination|output"):
        verify(tmp_path / "absent.csv", cleanup=True)


def test_csv_context_and_report_are_owned_by_file_adapter(tmp_path: Path) -> None:
    from cveta2.composition.verification import verify

    Image.new("RGB", (20, 30)).save(tmp_path / "a.jpg")
    source = tmp_path / "input.csv"
    frame = pd.DataFrame([row(right=21)])
    frame.to_csv(source, index=False)
    result = verify(
        source,
        profile="clearml-yolo",
        options=ValidationOptions(check_images=True, emit_warnings=False),
        output_dir=tmp_path / "cleaned",
        cleanup=True,
    )
    assert result.requires_cleanup
    assert (tmp_path / "cleaned" / "clean.csv").is_file()
    assert pd.read_csv(source).iloc[0]["bbox_x_br"] == 21


def test_application_csv_workflow_uses_injected_file_and_media_ports() -> None:
    from cveta2.application.ports.verification import (
        LoadedVerification,
        VerificationRequest,
    )
    from cveta2.application.use_cases.verify import verify
    from cveta2.domain.verification.models import (
        MediaInspection,
        Profile,
        ValidationResult,
    )

    events: list[str] = []
    context = ValidationOptions(base_dir=Path("/captured"))
    frame = pd.DataFrame([row()])

    class Files:
        def load(self, path: str | Path, options: ValidationOptions) -> LoadedVerification:
            assert path == "input.csv"
            assert options.base_dir is None
            events.append("load")
            return LoadedVerification(frame, Path("input.csv"), context)

        def persist(
            self,
            result: ValidationResult,
            directory: str | Path,
            *,
            cleanup: bool,
            input_path: Path,
        ) -> None:
            assert result.is_valid
            assert directory == "output"
            assert cleanup
            assert input_path == Path("input.csv")
            events.append("persist")

        def warn(self, result: ValidationResult) -> None:
            assert result.is_valid
            events.append("warn")

    class Inspector:
        def inspect(self, actual: pd.DataFrame, *, profile: Profile, options: ValidationOptions) -> MediaInspection:
            assert actual is frame
            assert profile == "clearml-yolo"
            assert options is context
            events.append("inspect")
            return MediaInspection()

    result = verify(
        VerificationRequest("input.csv", profile="clearml-yolo", output_dir="output", cleanup=True),
        files=Files(),
        inspector=Inspector(),
    )
    assert result.is_valid
    assert events == ["load", "inspect", "persist", "warn"]


@pytest.mark.parametrize("kind", ["rejected", "structural", "clean"])
def test_verify_cli_records_csv_outcome(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cveta2.interfaces.cli import main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    source = tmp_path / "input.csv"
    output = tmp_path / "output"
    frame = pd.DataFrame([row(right=21 if kind == "clean" else -1)])
    if kind == "structural":
        frame = frame[["image_name"]]
    frame.to_csv(source, index=False)
    args = ["verify", str(source), "--profile", "clearml-yolo", "--output-dir", str(output)]
    if kind == "clean":
        main([*args, "--clean"])
        assert (output / "clean.csv").is_file()
    else:
        with pytest.raises(SystemExit) as stopped:
            main(args)
        assert stopped.value.code == 1
    console = capsys.readouterr().out
    log = Path(console.splitlines()[-1].removeprefix("Журнал: ")).read_text(encoding="utf-8")
    assert '"code":' in log
    assert "Отклонённые строки: (2,)" in log or kind == "clean"


def test_verify_interruption_keeps_run_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cveta2.interfaces.cli import main

    source = tmp_path / "input.csv"
    pd.DataFrame([row()]).to_csv(source, index=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def interrupt(_path: Path) -> bytes:
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "read_bytes", interrupt)
    with pytest.raises(SystemExit) as stopped:
        main(["verify", str(source), "--profile", "clearml-yolo"])
    assert stopped.value.code == 1
    output = capsys.readouterr().out
    log = Path(output.splitlines()[-1].removeprefix("Журнал: ")).read_text(encoding="utf-8")
    assert str(source) in log
    assert "проверка прервана" in log


def test_verify_cli_reports_partial_log_on_write_failure(
    capture_info_logs: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cveta2.interfaces.cli import main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    original = os.fdopen

    def open_log(fd: int, *, mode: str, encoding: str) -> IO[str]:
        stream: IO[str] = original(fd, mode=mode, encoding=encoding)

        def write(message: str) -> int:
            if "Проверка CSV" in message:
                raise OSError("disk full")
            return original_write(message)

        original_write = stream.write
        monkeypatch.setattr(stream, "write", write)
        return stream

    monkeypatch.setattr(os, "fdopen", open_log)
    with pytest.raises(SystemExit) as stopped:
        main(["verify", str(tmp_path / "input.csv")])
    assert stopped.value.code == 2
    (path,) = (tmp_path / "cveta2" / "logs").glob("*.log")
    assert str(path) in capsys.readouterr().out
    assert path.read_text().startswith("Режим:")
    assert f"частичный файл: {path}" in capture_info_logs[-1]
    assert "disk full" in capture_info_logs[-1]


def test_verify_cli_logs_sanitized_early_error_on_each_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], capture_info_logs: list[str]
) -> None:
    from cveta2.interfaces.cli import main

    source = tmp_path / "input.csv"
    source.touch()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    invalid_threshold = "-172.25"

    paths = []
    for _ in range(2):
        with pytest.raises(SystemExit) as stopped:
            main(["verify", str(source), "--iou-threshold", invalid_threshold])
        assert stopped.value.code == 2
        path = Path(capsys.readouterr().out.splitlines()[-1].removeprefix("Журнал: "))
        paths.append(path)
        message = capture_info_logs[-1].removeprefix("Ошибка проверки: ")
        assert message.startswith("Некорректная конфигурация:")
        assert "iou_threshold" in message
        assert invalid_threshold not in message
        assert invalid_threshold not in path.read_text()
        assert f"Исход: {message}" in path.read_text()
    assert paths[0] != paths[1]


def test_verify_cli_reports_log_creation_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture_info_logs: list[str]
) -> None:
    from cveta2.interfaces.cli import main

    state = tmp_path / "state"
    state.touch()
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    with pytest.raises(SystemExit) as stopped:
        main(["verify", str(tmp_path / "input.csv")])
    assert stopped.value.code == 2
    assert str(state / "cveta2" / "logs") in capture_info_logs[-1]
    assert "NotADirectoryError" in capture_info_logs[-1]
    assert "частичный файл" not in capture_info_logs[-1]


def _issues(result_report: dict[str, object]) -> str:
    return json.dumps(result_report, default=str)


def test_url_shaped_image_path_findings_omit_the_value(tmp_path: Path) -> None:
    (tmp_path / "ghp_hunter2@github.com").mkdir()
    (tmp_path / "ghp_hunter2@github.com" / "a.jpg").write_bytes(b"not an image")
    plain = str(tmp_path / "plain" / "a.jpg")
    cells = ["ghp_hunter2@github.com/a.jpg", "/mnt/https://u:hunter2@h/a.jpg", "gone@host/a.jpg", plain]
    frame = pd.DataFrame([row(cell) for cell in cells])
    options = ValidationOptions(check_images=True, emit_warnings=False, base_dir=tmp_path)
    report = _issues(report_dict(verify_dataframe(frame, profile="clearml-yolo", options=options)))
    assert "hunter2" not in report
    assert "gone@host" not in report
    assert "Cannot read image (image_path is not printed: it looks like a URL): UnidentifiedImageError" in report
    assert "Image does not exist (image_path is not printed: it looks like a URL): FileNotFoundError" in report
    assert f"Image does not exist: {plain}" in report


def _without_path() -> pd.DataFrame:
    return pd.DataFrame([row("") | {"instance_shape": "box"}])


@pytest.mark.parametrize("root", ["tok_hunter2@host/imgs", "//u:hunter2@host/imgs"])
def test_url_shaped_image_root_findings_omit_the_path(tmp_path: Path, root: str) -> None:
    options = ValidationOptions(check_images=True, emit_warnings=False, base_dir=tmp_path, image_root=Path(root))
    report = _issues(report_dict(verify_dataframe(_without_path(), options=options)))
    assert "hunter2" not in report
    assert "Image does not exist (image_path is not printed: it looks like a URL): FileNotFoundError" in report


def test_plain_image_root_findings_still_print_the_path(tmp_path: Path) -> None:
    options = ValidationOptions(check_images=True, emit_warnings=False, image_root=tmp_path / "imgs")
    report = _issues(report_dict(verify_dataframe(_without_path(), options=options)))
    assert f"Image does not exist: {tmp_path / 'imgs' / 'a.jpg'}" in report
