"""
Decoding of the Roborock cloud map blob into :class:`MapData`.

The ``rr`` block layout (header fields, block types, pixel codes, the
heading quirk) follows the format as read by Piotr Machowski's
vacuum-map-parser-roborock (Apache-2.0,
https://github.com/PiotrMachowski/Python-package-vacuum-map-parser-roborock).
This module is a separate implementation, not a copy of that code, and the
tests check it against that parser's output.
"""

from __future__ import annotations

import gzip
import logging
import struct
import zlib

from .exceptions import MapDecryptError, MapParseError
from .map_data import MapData
from .map_point import MapPoint
from .map_segment import MapSegment
from .quadrilateral import Quadrilateral
from .virtual_wall import VirtualWall

log: logging.Logger = logging.getLogger("xiaomi_vacuum_sdk.map")

_MAGIC = b"rr"
_GZIP_MAGIC = b"\x1f\x8b"
# Little-endian file header: magic, header length, data length, major and
# minor version, map index, map sequence.
_FILE_HEADER = struct.Struct("<2shIhhII")
# Every block starts with its type, its header length and its data length.
_BLOCK_HEADER = struct.Struct("<hhI")
# The image block ends its header with top, left, height and width, whatever
# the format version puts before them.
_IMAGE_GEOMETRY = struct.Struct("<iiii")
_PATH_HEADER_LENGTH = 0x14
_ITEM_COUNT_OFFSET = 0x08
_COUNT = struct.Struct("<h")
_POSITION = struct.Struct("<ii")
_ANGLE = struct.Struct("<I")
# Coordinates are unsigned: the grid is centered near 25600 mm, so a map
# reaching past 7.2 m from the center has coordinates above 32767.
_POINT = struct.Struct("<HH")
_RECTANGLE = struct.Struct("<HHHH")
_QUADRILATERAL = struct.Struct("<HHHHHHHH")

_CHARGER = 1
_IMAGE = 2
_PATH = 3
_CURRENTLY_CLEANED_ZONES = 6
_ROBOT_POSITION = 8
_NO_GO_AREAS = 9
_VIRTUAL_WALLS = 10
_NO_MOPPING_AREAS = 12
_DECODED_BLOCKS = frozenset(
    {
        _CHARGER,
        _IMAGE,
        _PATH,
        _CURRENTLY_CLEANED_ZONES,
        _ROBOT_POSITION,
        _NO_GO_AREAS,
        _VIRTUAL_WALLS,
        _NO_MOPPING_AREAS,
    }
)

type _Block = tuple[bytes, bytes]
"""One block as ``(header, data)``."""

# Device coordinates are millimeters; one image cell covers 50 of them.
_RESOLUTION = 50
_PIXEL_OUTSIDE = 0x00
_PIXEL_WALL = 0x01
_PIXEL_SCANNED = 0x07
_PIXEL_INSIDE = 0xFF
_OBSTACLE_MASK = 0x07
_OBSTACLE_GREY_WALL = 0x00
_OBSTACLE_WALL = 0x01
_OBSTACLE_ROOM = 0x07
_ROOM_SHIFT = 3
_SIGNED_BYTE_RANGE = 256
_BYTE_MAXIMUM = 0xFF
_FLOOR = 1
_SCANNED_FLOOR = 2
_WALL = 255
_EXACT_PIXELS = {
    _PIXEL_OUTSIDE: 0,
    _PIXEL_INSIDE: _FLOOR,
    _PIXEL_SCANNED: _SCANNED_FLOOR,
    _PIXEL_WALL: _WALL,
}
# Room numbers 1-31 shift onto MapData's room values 3-33 (1 and 2 are floor).
_ROOM_PIXEL_OFFSET = 2


class RoborockMapDecoder:
    """
    Decodes the map blob of Roborock-built vacuums (e.g. ``rockrobo.vacuum.v1``).

    The cloud object is a gzip stream of the ``rr`` binary format: a file
    header, then typed blocks (charger, image, path, robot position, zones,
    no-go areas, virtual walls, ...). The image block is a grid of one byte
    per 50 mm cell, bottom row first, which the decoder translates to the
    :class:`MapData` pixel convention so the stock renderer draws it.
    Blocks the renderer has no layer for (go-to paths, obstacles, carpets)
    are skipped.
    """

    def decode(self, blob: bytes) -> MapData:
        """Decode one Roborock map blob, raising a :class:`MapError` subclass on failure."""
        raw = _unpack(blob)
        if len(raw) < _FILE_HEADER.size or raw[:2] != _MAGIC:
            msg = "Failed to parse map: missing the rr file header"
            raise MapParseError(msg)
        header_length = _FILE_HEADER.unpack_from(raw)[1]
        blocks = _blocks(raw, header_length)
        if _IMAGE not in blocks:
            msg = "Failed to parse map: the blob has no image block"
            raise MapParseError(msg)
        image_header, image_data = blocks[_IMAGE]
        top, left, height, width = _IMAGE_GEOMETRY.unpack_from(
            image_header, len(image_header) - _IMAGE_GEOMETRY.size
        )
        if width <= 0 or height <= 0 or len(image_data) < width * height:
            msg = f"Failed to parse map: no drawable {width}x{height} grid in the image block"
            raise MapParseError(msg)
        cells = image_data[: width * height]
        log.debug("Roborock map image: %sx%s at (%s, %s)", width, height, left, top)
        return MapData(
            width=width,
            height=height,
            origin_x=left * _RESOLUTION,
            origin_y=top * _RESOLUTION,
            resolution=_RESOLUTION,
            pixels=bytes(_pixel(value) for value in cells),
            charger=_position(blocks.get(_CHARGER)),
            vacuum=_position(blocks.get(_ROBOT_POSITION)),
            path=_path(blocks.get(_PATH)),
            virtual_walls=tuple(
                VirtualWall(*values) for values in _items(_RECTANGLE, blocks.get(_VIRTUAL_WALLS))
            ),
            no_go_zones=_quadrilaterals(blocks.get(_NO_GO_AREAS)),
            no_mop_zones=_quadrilaterals(blocks.get(_NO_MOPPING_AREAS)),
            zones=tuple(
                Quadrilateral.from_rectangle(*values)
                for values in _items(_RECTANGLE, blocks.get(_CURRENTLY_CLEANED_ZONES))
            ),
            segments=tuple(MapSegment(room, "") for room in sorted(_rooms(cells))),
        )


def _blocks(raw: bytes, header_length: int) -> dict[int, _Block]:
    """Split the payload into its typed blocks; a repeated type keeps the last one."""
    blocks: dict[int, _Block] = {}
    position = header_length
    while position + _BLOCK_HEADER.size <= len(raw):
        block_type, block_header_length, data_length = _BLOCK_HEADER.unpack_from(raw, position)
        data_start = position + block_header_length
        if block_header_length < _BLOCK_HEADER.size or data_start + data_length > len(raw):
            msg = f"Failed to parse map: block {block_type} runs past the end of the blob"
            raise MapParseError(msg)
        if block_type in _DECODED_BLOCKS:
            blocks[block_type] = (
                raw[position:data_start],
                raw[data_start : data_start + data_length],
            )
        else:
            log.debug("Skipping Roborock map block %s (%s bytes)", block_type, data_length)
        position = data_start + data_length
    return blocks


def _unpack(blob: bytes) -> bytes:
    if not blob.startswith(_GZIP_MAGIC):
        return blob
    try:
        return gzip.decompress(blob)
    except (OSError, EOFError, zlib.error) as exception:
        msg = f"Failed to decode map: {exception}"
        raise MapDecryptError(msg) from exception


def _position(block: _Block | None) -> MapPoint | None:
    if block is None:
        return None
    data = block[1]
    if len(data) < _POSITION.size:
        return None
    x, y = _POSITION.unpack_from(data)
    angle: float | None = None
    if len(data) >= _POSITION.size + _ANGLE.size:
        (raw_angle,) = _ANGLE.unpack_from(data, _POSITION.size)
        # A heading past one byte is a negative angle in the low byte, the way
        # the reference parser reads it.
        angle = (
            (raw_angle & _BYTE_MAXIMUM) - _SIGNED_BYTE_RANGE
            if raw_angle > _BYTE_MAXIMUM
            else raw_angle
        )
    return MapPoint(x, y, angle)


def _path(block: _Block | None) -> tuple[MapPoint, ...]:
    if block is None:
        return ()
    header, data = block
    # The path block's header is _PATH_HEADER_LENGTH bytes long, so its data
    # is the point list itself.
    if len(header) != _PATH_HEADER_LENGTH:
        log.debug("Unexpected Roborock path header length %s", len(header))
    return tuple(
        MapPoint(x, y)
        for x, y in (
            _POINT.unpack_from(data, offset)
            for offset in range(0, len(data) - _POINT.size + 1, _POINT.size)
        )
    )


def _items(layout: struct.Struct, block: _Block | None) -> list[tuple[int, ...]]:
    if block is None:
        return []
    header, data = block
    if len(header) < _ITEM_COUNT_OFFSET + _COUNT.size:
        return []
    (count,) = _COUNT.unpack_from(header, _ITEM_COUNT_OFFSET)
    count = min(count, len(data) // layout.size)
    return [layout.unpack_from(data, index * layout.size) for index in range(count)]


def _quadrilaterals(block: _Block | None) -> tuple[Quadrilateral, ...]:
    return tuple(Quadrilateral(*values) for values in _items(_QUADRILATERAL, block))


def _pixel(value: int) -> int:
    exact = _EXACT_PIXELS.get(value)
    if exact is not None:
        return exact
    obstacle = value & _OBSTACLE_MASK
    if obstacle in {_OBSTACLE_GREY_WALL, _OBSTACLE_WALL}:
        return _WALL
    if obstacle == _OBSTACLE_ROOM:
        return (value >> _ROOM_SHIFT) + _ROOM_PIXEL_OFFSET
    return _FLOOR


def _rooms(cells: bytes) -> set[int]:
    return {
        value >> _ROOM_SHIFT
        for value in set(cells)
        if value not in {_PIXEL_INSIDE, _PIXEL_SCANNED} and value & _OBSTACLE_MASK == _OBSTACLE_ROOM
    }
