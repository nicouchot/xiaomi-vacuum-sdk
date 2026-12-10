"""Synthetic Roborock map blobs: a tiny map built block by block from the format."""

from __future__ import annotations

import gzip
import struct

WIDTH = 4
HEIGHT = 3
LEFT = 500
TOP = 490
# Bottom row first: outside and a wall; floor, a scanned cell and room 16;
# a grey wall, a wall of the newer format and room 17.
CELLS = bytes([0x00, 0x01, 0x01, 0x00, 0xFF, 0x07, 0x87, 0xFF, 0x08, 0x09, 0x8F, 0x00])
CHARGER = (25150, 24550, 90)
ROBOT = (25100, 24600, 0xFFFFFFA6)
PATH = ((25150, 24550), (25120, 24580), (25100, 24600))
ZONE = (25000, 24500, 25200, 24700)
NO_GO = (25000, 24500, 25100, 24500, 25100, 24600, 25000, 24600)
WALL = (25000, 24800, 25200, 24800)


def block(block_type: int, data: bytes, header_extra: bytes = b"") -> bytes:
    """One block: type, header length, data length, extra header bytes, data."""
    header_length = 8 + len(header_extra)
    return struct.pack("<hhI", block_type, header_length, len(data)) + header_extra + data


def counted(block_type: int, layout: str, items: list[tuple[int, ...]]) -> bytes:
    """A block whose header counts its items at offset 0x08, as zones and walls do."""
    data = b"".join(struct.pack(layout, *item) for item in items)
    return block(block_type, data, struct.pack("<hh", len(items), 0))


def image(cells: bytes = CELLS, width: int = WIDTH, height: int = HEIGHT) -> bytes:
    """The image block; its header ends with top, left, height and width."""
    geometry = struct.pack("<iiii", TOP, LEFT, height, width)
    return block(2, cells, struct.pack("<i", 0) + geometry)


def position(block_type: int, x: int, y: int, angle: int | None = None) -> bytes:
    """A charger (1) or robot position (8) block."""
    data = struct.pack("<ii", x, y)
    if angle is not None:
        data += struct.pack("<I", angle)
    return block(block_type, data)


def path(points: tuple[tuple[int, int], ...] = PATH) -> bytes:
    """A path block: a 20-byte header (length, count, point size, angle), then points."""
    data = b"".join(struct.pack("<hh", x, y) for x, y in points)
    extra = struct.pack("<III", len(points), 4, 0)
    return block(3, data, extra)


def payload(*blocks: bytes) -> bytes:
    """The ``rr`` file: a 20-byte header, then the blocks."""
    body = b"".join(blocks)
    header = struct.pack("<2shIhhII", b"rr", 0x14, len(body), 1, 0, 0, 7)
    return header + body


def full_map() -> bytes:
    """Every decoded block, plus an obstacle block the decoder skips."""
    return payload(
        position(1, *CHARGER),
        image(),
        path(),
        counted(6, "<hhhh", [ZONE]),
        position(8, *ROBOT),
        counted(9, "<hhhhhhhh", [NO_GO]),
        counted(10, "<hhhh", [WALL]),
        counted(12, "<hhhhhhhh", [NO_GO]),
        counted(13, "<hhh", [(25100, 24600, 2)]),
        block(1024, b"\x00" * 20),
    )


def compressed(raw: bytes) -> bytes:
    """The blob as the cloud serves it."""
    return gzip.compress(raw)
