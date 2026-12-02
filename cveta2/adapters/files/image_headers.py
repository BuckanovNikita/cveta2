"""Image formats and oriented dimensions for managed publication."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from io import SEEK_END
from pathlib import Path
from typing import TYPE_CHECKING

import imagesize  # type: ignore[import-untyped]  # The distribution has no py.typed marker.
from PIL import ExifTags, Image, UnidentifiedImageError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import BinaryIO, Literal

_PILLOW_FORMATS = ("JPEG", "BMP", "TIFF", "JPEG2000", "PNG")
_AVIF_BRANDS = {b"avif", b"avis"}
_SWAPPED_ORIENTATIONS = (5, 6, 7, 8)
_ISPE_PAYLOAD_SIZE = 12
_SIGNATURE_SIZE = 16
_WEBP_HEADER_SIZES = {b"VP8 ": 10, b"VP8L": 5, b"VP8X": 10}
_ANIMATION_FRAME_HEADER_SIZE = 16
_CHUNK_HEADER_SIZE = 8
_TIFF_MAGIC = 42
_TIFF_HEADER_SIZE = 8


def _embedded_orientation(stream: BinaryIO, length: int) -> int | None:
    start = stream.tell()
    end = start + length
    head = stream.read(min(length, _TIFF_HEADER_SIZE))
    if head.startswith(b"Exif\0\0"):
        start += 6
        stream.seek(start)
        head = stream.read(min(end - start, _TIFF_HEADER_SIZE))
    if len(head) != _TIFF_HEADER_SIZE or head[:2] not in {b"II", b"MM"}:
        raise UnidentifiedImageError("Invalid embedded EXIF header")
    order: Literal["little", "big"] = "little" if head[:2] == b"II" else "big"
    if int.from_bytes(head[2:4], order) != _TIFF_MAGIC:
        raise UnidentifiedImageError("Invalid embedded EXIF header")
    directory = start + int.from_bytes(head[4:], order)
    if directory + 2 > end:
        raise UnidentifiedImageError("Invalid embedded EXIF directory")
    stream.seek(directory)
    entries = int.from_bytes(stream.read(2), order)
    if stream.tell() + entries * 12 > end:
        raise UnidentifiedImageError("Truncated embedded EXIF directory")
    for _ in range(entries):
        entry = stream.read(12)
        if int.from_bytes(entry[:2], order) == ExifTags.Base.Orientation:
            return int.from_bytes(entry[8:10], order)
    return None


def _png_orientation(stream: BinaryIO) -> int | None:
    """Find a late eXIf chunk by seeking over the intervening chunks."""
    end = stream.seek(0, SEEK_END)
    stream.seek(8)
    while stream.tell() + 8 <= end:
        header = stream.read(8)
        length = int.from_bytes(header[:4])
        kind = header[4:]
        next_chunk = stream.tell() + length + 4
        if next_chunk > end or kind == b"IEND":
            break
        if kind == b"eXIf":
            return _embedded_orientation(stream, length)
        stream.seek(next_chunk)
    return None


def _webp_size(stream: BinaryIO, kind: bytes, riff_end: int) -> tuple[int, int]:
    header_size = _WEBP_HEADER_SIZES.get(kind, 0)
    chunk_length = int.from_bytes(stream.read(4), "little")
    if not header_size or chunk_length < header_size or stream.tell() + chunk_length + chunk_length % 2 > riff_end:
        raise UnidentifiedImageError("Invalid WebP chunk size")
    header = stream.read(header_size)
    if len(header) != header_size:
        raise UnidentifiedImageError("Invalid WebP header")
    if kind == b"VP8 " and header[3:6] == b"\x9d\x01\x2a":
        return int.from_bytes(header[6:8], "little") & 0x3FFF, int.from_bytes(header[8:10], "little") & 0x3FFF
    if kind == b"VP8L" and header.startswith(b"\x2f"):
        dimensions = int.from_bytes(header[1:], "little")
        return (dimensions & 0x3FFF) + 1, ((dimensions >> 14) & 0x3FFF) + 1
    if kind == b"VP8X" and chunk_length == header_size:
        return int.from_bytes(header[4:7], "little") + 1, int.from_bytes(header[7:10], "little") + 1
    raise UnidentifiedImageError("Invalid WebP header")


def _webp_extended_orientation(stream: BinaryIO, riff_end: int) -> int | None:
    """Require a frame chunk and read any EXIF inside the declared RIFF container."""
    first_chunk = stream.tell()
    end = min(riff_end, stream.seek(0, SEEK_END))
    stream.seek(first_chunk)
    frame_header = False
    orientation = None
    while stream.tell() + 8 <= end:
        header = stream.read(8)
        kind = header[:4]
        length = int.from_bytes(header[4:], "little")
        next_chunk = stream.tell() + length + length % 2
        if next_chunk > riff_end:
            raise UnidentifiedImageError("WebP chunk extends outside the RIFF container")
        still_header = kind in (b"VP8 ", b"VP8L") and length >= _WEBP_HEADER_SIZES[kind]
        animated_header = (
            kind == b"ANMF"
            and length >= _ANIMATION_FRAME_HEADER_SIZE + _CHUNK_HEADER_SIZE
            and stream.tell() + _ANIMATION_FRAME_HEADER_SIZE <= end
        )
        frame_header = frame_header or still_header or animated_header
        if next_chunk > end:
            break
        if kind == b"EXIF":
            orientation = _embedded_orientation(stream, length)
        stream.seek(next_chunk)
    if not frame_header:
        raise UnidentifiedImageError("Extended WebP has no frame header")
    return orientation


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
    table_header_size = 8
    if table.end - table.start < table_header_size:
        return ()
    version = int.from_bytes(stream.read(1))
    large_indexes = int.from_bytes(stream.read(3)) & 1
    index_size = 1 + large_indexes
    entry_size = 2 if version == 0 else 4
    for _ in range(int.from_bytes(stream.read(4))):
        if stream.tell() + entry_size + 1 > table.end:
            break
        entry = stream.read(entry_size)
        index_bytes = int.from_bytes(stream.read(1)) * index_size
        if stream.tell() + index_bytes > table.end:
            break
        if int.from_bytes(entry) == item_id:
            indexes = stream.read(index_bytes)
            return tuple(
                int.from_bytes(indexes[start : start + index_size]) & (0x7FFF if large_indexes else 0x7F)
                for start in range(0, len(indexes), index_size)
            )
        stream.seek(stream.tell() + index_bytes)
    return ()


def _avif_primary_size(stream: BinaryIO) -> tuple[int, int, int | None]:
    """Read dimensions and any rotation associated with the primary AVIF item."""
    file_end = stream.seek(0, SEEK_END)
    meta = next((box for box in _boxes(stream, 0, file_end) if box.kind == b"meta"), None)
    if meta is None:
        return -1, -1, None
    children = {box.kind: box for box in _boxes(stream, meta.start + 4, meta.end)}
    primary = children.get(b"pitm")
    properties = children.get(b"iprp")
    if primary is None or properties is None:
        return -1, -1, None
    stream.seek(primary.start)
    version = int.from_bytes(stream.read(1))
    item_id_size = 2 if version == 0 else 4
    if primary.start + 4 + item_id_size > primary.end:
        return -1, -1, None
    stream.seek(primary.start + 4)
    item_id = int.from_bytes(stream.read(item_id_size))

    associations = tuple(_boxes(stream, properties.start, properties.end))
    container = next((box for box in associations if box.kind == b"ipco"), None)
    if container is None:
        return -1, -1, None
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
    return width, height, rotation


@dataclass(frozen=True)
class _AvifMetadataStream:
    stream: BinaryIO

    def read(self, size: int = -1) -> bytes:
        # A media-first AVIF can contain compressed data within imagesize's format lookahead.
        if self.stream.tell() == 0:
            size = _SIGNATURE_SIZE if size < 0 else min(_SIGNATURE_SIZE, size)
        return self.stream.read(size)

    def tell(self) -> int:
        return self.stream.tell()

    def seek(self, offset: int, whence: int = 0) -> int:
        return self.stream.seek(offset, whence)


def _checked_dimensions(width: int, height: int) -> tuple[int, int]:
    if min(width, height) <= 0:
        raise UnidentifiedImageError("Invalid image dimensions")
    if Image.MAX_IMAGE_PIXELS is not None and width * height > 2 * Image.MAX_IMAGE_PIXELS:
        raise Image.DecompressionBombError(f"Image size {width} x {height} exceeds Pillow's pixel limit")
    return width, height


def read_image_header(source: Path | BinaryIO) -> tuple[tuple[int, int], str | None]:
    """Read format and oriented dimensions while leaving pixel data unread."""
    try:
        if isinstance(source, Path):
            with source.open("rb", buffering=0) as stream:
                return _read_header(stream)
        return _read_header(source)
    except struct.error as error:
        raise UnidentifiedImageError("Malformed image header metadata") from error


def _read_header(source: BinaryIO) -> tuple[tuple[int, int], str | None]:
    source.seek(0)
    prefix = source.read(_SIGNATURE_SIZE)
    if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        kind = prefix[12:16]
        riff_end = 8 + int.from_bytes(prefix[4:8], "little")
        width, height = _checked_dimensions(*_webp_size(source, kind, riff_end))
        if kind == b"VP8X" and _webp_extended_orientation(source, riff_end) in _SWAPPED_ORIENTATIONS:
            width, height = height, width
        return (width, height), "WEBP"
    if prefix[4:8] == b"ftyp" and _avif_brand(source, prefix):
        width, height, rotation = _avif_primary_size(source)
        _checked_dimensions(width, height)
        if rotation is not None:
            return ((height, width) if rotation % 2 else (width, height)), "AVIF"
        info = imagesize.get_info(_AvifMetadataStream(source), dpi=False, channels=False, colors=False)
        return ((height, width) if info.rotation in _SWAPPED_ORIENTATIONS else (width, height)), "AVIF"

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
            orientation = _png_orientation(source)
        if orientation in _SWAPPED_ORIENTATIONS:
            width, height = height, width
        return (width, height), image.format
