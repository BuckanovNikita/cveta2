"""Image formats and oriented dimensions for managed publication."""

from __future__ import annotations

from dataclasses import dataclass
from io import SEEK_END, BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

import imagesize  # type: ignore[import-untyped]  # The distribution has no py.typed marker.
from PIL import ExifTags, Image, UnidentifiedImageError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import BinaryIO

_PILLOW_FORMATS = ("JPEG", "BMP", "TIFF", "JPEG2000", "PNG")
_AVIF_BRANDS = {b"avif", b"avis"}
_SWAPPED_ORIENTATIONS = (5, 6, 7, 8)
_ISPE_PAYLOAD_SIZE = 12


def _chunk_exif(stream: BinaryIO, *, png: bool) -> bytes:
    """Find EXIF metadata after skipping image data by chunk length."""
    end = stream.seek(0, SEEK_END)
    stream.seek(8 if png else 12)
    while stream.tell() + 8 <= end:
        header = stream.read(8)
        length = int.from_bytes(header[:4] if png else header[4:], "big" if png else "little")
        kind = header[4:] if png else header[:4]
        next_chunk = stream.tell() + length + (4 if png else length % 2)
        if next_chunk > end or (png and kind == b"IEND"):
            break
        if kind == (b"eXIf" if png else b"EXIF"):
            return stream.read(length)
        stream.seek(next_chunk)
    return b""


def _orientation(exif_data: bytes) -> object:
    exif = Image.Exif()
    if exif_data:
        exif.load(exif_data)
    return exif.get(274)


def _webp_size(stream: BinaryIO, kind: bytes) -> tuple[int, int]:
    header_size = {b"VP8 ": 10, b"VP8L": 5, b"VP8X": 10}.get(kind, 0)
    chunk_length = int.from_bytes(stream.read(4), "little")
    header = stream.read(header_size) if chunk_length >= header_size else b""
    if not header_size or len(header) != header_size:
        raise UnidentifiedImageError("Invalid WebP header")
    if kind == b"VP8 " and header[3:6] == b"\x9d\x01\x2a":
        return int.from_bytes(header[6:8], "little") & 0x3FFF, int.from_bytes(header[8:10], "little") & 0x3FFF
    if kind == b"VP8L" and header.startswith(b"\x2f"):
        dimensions = int.from_bytes(header[1:], "little")
        return (dimensions & 0x3FFF) + 1, ((dimensions >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":
        return int.from_bytes(header[4:7], "little") + 1, int.from_bytes(header[7:10], "little") + 1
    raise UnidentifiedImageError("Invalid WebP header")


def _avif_brand(stream: BinaryIO, prefix: bytes) -> bool:
    if prefix[8:12] in _AVIF_BRANDS:
        return True
    if prefix[8:12] not in {b"mif1", b"msf1"}:
        return False
    box_size = int.from_bytes(prefix[:4])
    if box_size > stream.seek(0, SEEK_END):
        return False
    stream.seek(16)
    return any(stream.read(4) in _AVIF_BRANDS for _ in range(16, box_size - 3, 4))


@dataclass(frozen=True)
class _Box:
    kind: bytes
    start: int
    end: int


def _boxes(stream: BinaryIO, start: int, end: int) -> Iterator[_Box]:
    while start + 8 <= end:
        stream.seek(start)
        header = stream.read(8)
        length = int.from_bytes(header[:4])
        payload = start + 8
        if length == 1:
            length = int.from_bytes(stream.read(8))
            payload += 8
        elif length == 0:
            length = end - start
        if not payload <= start + length <= end:
            break
        start += length
        yield _Box(header[4:], payload, start)


def _primary_associations(stream: BinaryIO, table: _Box, item_id: int) -> tuple[int, ...]:
    stream.seek(table.start)
    data = BytesIO(stream.read(table.end - table.start))
    version = int.from_bytes(data.read(1))
    large_indexes = int.from_bytes(data.read(3)) & 1
    index_size = 1 + large_indexes
    for _ in range(int.from_bytes(data.read(4))):
        entry = data.read(2 if version == 0 else 4)
        if not entry:
            break
        indexes = data.read(int.from_bytes(data.read(1)) * index_size)
        if int.from_bytes(entry) == item_id:
            return tuple(
                int.from_bytes(indexes[start : start + index_size]) & (0x7FFF if large_indexes else 0x7F)
                for start in range(0, len(indexes), index_size)
            )
    return ()


def _avif_primary_size(stream: BinaryIO) -> tuple[int, int]:
    """Handle the one-byte irot property that imagesize 2.0.1 cannot read."""
    file_end = stream.seek(0, SEEK_END)
    meta = next((box for box in _boxes(stream, 0, file_end) if box.kind == b"meta"), None)
    if meta is None:
        return -1, -1
    children = {box.kind: box for box in _boxes(stream, meta.start + 4, meta.end)}
    primary = children.get(b"pitm")
    properties = children.get(b"iprp")
    if primary is None or properties is None:
        return -1, -1
    stream.seek(primary.start)
    version = int.from_bytes(stream.read(1))
    stream.seek(primary.start + 4)
    item_id = int.from_bytes(stream.read(2 if version == 0 else 4))

    associations = tuple(_boxes(stream, properties.start, properties.end))
    container = next((box for box in associations if box.kind == b"ipco"), None)
    if container is None:
        return -1, -1
    selected = {
        index
        for table in associations
        if table.kind == b"ipma"
        for index in _primary_associations(stream, table, item_id)
    }
    width = height = -1
    rotation = None
    for index, box in enumerate(_boxes(stream, container.start, container.end), 1):
        if index not in selected:
            continue
        if box.kind == b"ispe" and box.end - box.start >= _ISPE_PAYLOAD_SIZE:
            stream.seek(box.start + 4)
            width, height = int.from_bytes(stream.read(4)), int.from_bytes(stream.read(4))
        elif box.kind == b"irot" and box.end - box.start == 1:
            stream.seek(box.start)
            rotation = int.from_bytes(stream.read(1)) & 3
    if rotation is None:
        return -1, -1
    return (height, width) if rotation % 2 else (width, height)


def _checked_dimensions(width: int, height: int) -> tuple[int, int]:
    if min(width, height) <= 0:
        raise UnidentifiedImageError("Invalid image dimensions")
    if Image.MAX_IMAGE_PIXELS is not None and width * height > 2 * Image.MAX_IMAGE_PIXELS:
        raise Image.DecompressionBombError(f"Image size {width} x {height} exceeds Pillow's pixel limit")
    return width, height


def read_image_header(source: Path | BinaryIO) -> tuple[tuple[int, int], str | None]:
    """Read format and oriented dimensions while leaving pixel data unread."""
    if isinstance(source, Path):
        with source.open("rb", buffering=0) as stream:
            return read_image_header(stream)

    source.seek(0)
    prefix = source.read(16)
    if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        width, height = _checked_dimensions(*_webp_size(source, prefix[12:16]))
        if _orientation(_chunk_exif(source, png=False)) in _SWAPPED_ORIENTATIONS:
            width, height = height, width
        return (width, height), "WEBP"
    if prefix[4:8] == b"ftyp" and _avif_brand(source, prefix):
        width, height = imagesize.get(source)
        if min(width, height) <= 0:
            width, height = _avif_primary_size(source)
        return _checked_dimensions(width, height), "AVIF"

    with Image.open(source, formats=_PILLOW_FORMATS) as image:
        width, height = image.size
        # PNG's getexif() calls load() when metadata follows the first IDAT chunk.
        exif = Image.Image.getexif(image)
        orientation = exif.get(ExifTags.Base.Orientation)
        if image.format == "TIFF":
            # Pillow can publish an already-oriented size for TIFF. Derive it once from the stored axes.
            width = exif.get(ExifTags.Base.ImageWidth, width)
            height = exif.get(ExifTags.Base.ImageLength, height)
        if image.format == "PNG" and orientation is None:
            orientation = _orientation(_chunk_exif(source, png=True))
        if orientation in _SWAPPED_ORIENTATIONS:
            width, height = height, width
        return (width, height), image.format
