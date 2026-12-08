"""Bounded local JPG/PNG decoding; no file paths or external resources."""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import struct

from PIL import Image, UnidentifiedImageError

MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_PIXELS = 16_000_000


def image_metadata(data: bytes) -> tuple[str, int, int, int]:
    orientation = 1
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        width, height = struct.unpack_from(">II", data, 16)
        return "image/png", width, height, orientation
    if not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("PHOTO_FORMAT_INVALID")
    offset = 2
    dimensions = None
    while offset + 4 <= len(data):
        if data[offset] != 255:
            raise ValueError("PHOTO_IMAGE_INVALID")
        marker = data[offset + 1]
        offset += 2
        if marker in (0xD9, 0xDA):
            break
        length = int.from_bytes(data[offset:offset + 2], "big")
        if length < 2 or offset + length > len(data):
            raise ValueError("PHOTO_IMAGE_INVALID")
        payload = data[offset + 2:offset + length]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height, width = struct.unpack_from(">HH", payload, 1)
            dimensions = (width, height)
        if marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
            tiff = payload[6:]
            if tiff[:2] not in (b"II", b"MM"):
                raise ValueError("PHOTO_EXIF_INVALID")
            endian = "<" if tiff[:2] == b"II" else ">"
            first = struct.unpack_from(endian + "I", tiff, 4)[0]
            count = struct.unpack_from(endian + "H", tiff, first)[0]
            for index in range(count):
                entry = first + 2 + index * 12
                tag, kind, size = struct.unpack_from(endian + "HHI", tiff, entry)
                if tag == 0x112:
                    if kind != 3 or size != 1:
                        raise ValueError("PHOTO_EXIF_INVALID")
                    orientation = struct.unpack_from(endian + "H", tiff, entry + 8)[0]
                    if orientation not in range(1, 9):
                        raise ValueError("PHOTO_EXIF_INVALID")
        offset += length
    if dimensions is None:
        raise ValueError("PHOTO_IMAGE_INVALID")
    return "image/jpeg", *dimensions, orientation


def validate_photo(value: dict) -> None:
    try:
        data = base64.b64decode(value["data_base64"], validate=True)
        if not 0 < len(data) <= MAX_PHOTO_BYTES:
            raise ValueError("PHOTO_BYTE_LIMIT")
        media, width, height, orientation = image_metadata(data)
        if width < 1 or height < 1 or width * height > MAX_PHOTO_PIXELS:
            raise ValueError("PHOTO_PIXEL_LIMIT")
        # Header limits precede the actual decode to bound decompression memory.
        try:
            with Image.open(io.BytesIO(data)) as decoded:
                if decoded.size != (width, height):
                    raise ValueError("PHOTO_DECODE_DIMENSION_MISMATCH")
                decoded.load()
        except ValueError as exc:
            if str(exc) == "PHOTO_DECODE_DIMENSION_MISMATCH":
                raise
            raise ValueError("PHOTO_IMAGE_INVALID") from exc
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
            raise ValueError("PHOTO_IMAGE_INVALID") from exc
        shown = (height, width) if orientation in (5, 6, 7, 8) else (width, height)
        if media != value["media_type"] or shown != (value["width"], value["height"]):
            raise ValueError("PHOTO_METADATA_MISMATCH")
        if hashlib.sha256(data).hexdigest() != value["sha256"]:
            raise ValueError("PHOTO_HASH_MISMATCH")
    except (binascii.Error, struct.error, RuntimeError) as exc:
        raise ValueError("PHOTO_IMAGE_INVALID") from exc
