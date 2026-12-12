"""Tiny hand-built animated images (structure only, enough for magic-byte sniffing)."""
import struct
import zlib


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


# APNG: a PNG whose acTL (animation control) chunk comes before IDAT. 1x1, 2 frames, loop forever.
APNG = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + _png_chunk(b"acTL", struct.pack(">II", 2, 0))
        + _png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00")) + _png_chunk(b"IEND", b""))


def webp(chunk: bytes = b"VP8X", payload: bytes = b"\x02" + b"\x00" * 9) -> bytes:
    """RIFF/WEBP container; the default VP8X header has the animation flag (0x02) set."""
    body = b"WEBP" + chunk + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(body)) + body


ANIMATED_WEBP = webp()
