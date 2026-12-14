"""Roborock map decoding: blocks, pixels, rooms, restrictions and rendering."""

from __future__ import annotations

import io
import struct

import pytest
from PIL import Image

from roborock_fixtures import (
    CHARGER,
    HEIGHT,
    LEFT,
    NO_GO,
    PATH,
    TOP,
    WALL,
    WIDTH,
    ZONE,
    block,
    compressed,
    counted,
    full_map,
    image,
    path,
    payload,
    position,
)
from xiaomi_vacuum_sdk import (
    CoordinateSystem,
    MapDecryptError,
    MapError,
    MapParseError,
    MapPoint,
    MapRenderer,
    MapSegment,
    Quadrilateral,
    RenderOptions,
    RoborockMapDecoder,
    VirtualWall,
)


def decode(blob: bytes):
    return RoborockMapDecoder().decode(blob)


def test_decodes_the_gzip_blob_the_cloud_serves():
    assert decode(compressed(full_map())) == decode(full_map())


def test_image_geometry_becomes_millimeter_origin_and_resolution():
    map_data = decode(compressed(full_map()))
    assert (map_data.width, map_data.height) == (WIDTH, HEIGHT)
    assert (map_data.origin_x, map_data.origin_y) == (LEFT * 50, TOP * 50)
    assert map_data.resolution == 50


def test_pixels_follow_the_map_data_convention():
    """Outside, wall, floor, scanned floor and rooms, bottom row first."""
    assert decode(full_map()).pixels == bytes([0, 255, 255, 0, 1, 2, 18, 1, 255, 255, 19, 0])


def test_an_unknown_cell_kind_is_drawn_as_floor():
    assert decode(payload(image(bytes([0x0A]), 1, 1))).pixels == bytes([1])


def test_rooms_painted_in_the_image_become_unnamed_segments():
    assert decode(full_map()).segments == (MapSegment(16, ""), MapSegment(17, ""))


def test_charger_and_robot_positions_carry_their_heading():
    map_data = decode(full_map())
    assert map_data.charger == MapPoint(*CHARGER)
    # A heading past one byte is a negative angle in its low byte.
    assert map_data.vacuum == MapPoint(25100, 24600, -90)


def test_a_position_without_heading_has_no_angle():
    map_data = decode(payload(image(), position(8, 25100, 24600)))
    assert map_data.vacuum == MapPoint(25100, 24600, None)


def test_a_truncated_position_is_ignored():
    assert decode(payload(image(), block(1, b"\x01\x02"))).charger is None


def test_path_points_are_decoded_in_order():
    assert decode(full_map()).path == tuple(MapPoint(x, y) for x, y in PATH)


def test_a_path_header_of_another_length_still_yields_its_points():
    odd = block(3, struct.pack("<HHHH", 25100, 24600, 25110, 24610), b"\x00" * 4)
    assert decode(payload(image(), odd)).path == (
        MapPoint(25100, 24600),
        MapPoint(25110, 24610),
    )


def test_coordinates_past_the_signed_range_stay_positive():
    """A map reaching past 7.2 m from the grid center has coordinates above 32767."""
    far = ((25150, 24550), (33000, 34000))
    far_wall = (25000, 24800, 36000, 24800)
    far_area = (25000, 24500, 33000, 24500, 33000, 34000, 25000, 34000)
    map_data = decode(
        payload(
            image(),
            path(far),
            counted(6, "<HHHH", [(25000, 24500, 33000, 34000)]),
            counted(9, "<HHHHHHHH", [far_area]),
            counted(10, "<HHHH", [far_wall]),
        )
    )
    assert map_data.path == tuple(MapPoint(x, y) for x, y in far)
    assert map_data.zones == (Quadrilateral.from_rectangle(25000, 24500, 33000, 34000),)
    assert map_data.no_go_zones == (Quadrilateral(*far_area),)
    assert map_data.virtual_walls == (VirtualWall(*far_wall),)


def test_zones_walls_and_restricted_areas_are_decoded():
    map_data = decode(full_map())
    assert map_data.zones == (Quadrilateral.from_rectangle(*ZONE),)
    assert map_data.virtual_walls == (VirtualWall(*WALL),)
    assert map_data.no_go_zones == (Quadrilateral(*NO_GO),)
    assert map_data.no_mop_zones == (Quadrilateral(*NO_GO),)


def test_a_count_past_the_data_is_clamped():
    header = struct.pack("<hh", 5, 0)
    walls = block(10, struct.pack("<HHHH", *WALL), header)
    assert decode(payload(image(), walls)).virtual_walls == (VirtualWall(*WALL),)


def test_a_counted_block_without_a_count_holds_nothing():
    assert decode(payload(image(), block(10, struct.pack("<HHHH", *WALL)))).virtual_walls == ()


def test_a_map_without_overlays_has_empty_layers():
    map_data = decode(payload(image()))
    assert map_data.charger is None
    assert map_data.vacuum is None
    assert map_data.path == ()
    assert map_data.zones == ()


def test_projection_matches_the_reference_parser():
    """The reference parser puts the charger on cell (3, 1) and the robot on (2, 0)."""
    coordinates = CoordinateSystem.for_map(decode(full_map()), scale=1)
    assert coordinates.to_image(MapPoint(*CHARGER[:2])) == (3, 1)
    assert coordinates.to_image(MapPoint(25100, 24600)) == (2, 0)


def test_renders_through_the_stock_renderer():
    rendered = MapRenderer(RenderOptions(scale=4, border=0)).render_map_data(
        decode(compressed(full_map()))
    )
    assert Image.open(io.BytesIO(rendered.png)).size == (WIDTH * 4, HEIGHT * 4)


def test_a_corrupt_gzip_stream_is_a_decrypt_error():
    with pytest.raises(MapDecryptError, match="Failed to decode map"):
        decode(compressed(full_map())[:30])


@pytest.mark.parametrize("blob", [b"", b"xx" + b"\x00" * 30])
def test_a_blob_without_the_rr_header_is_a_parse_error(blob):
    with pytest.raises(MapParseError, match="rr file header"):
        decode(blob)


def test_a_map_without_an_image_block_is_a_parse_error():
    with pytest.raises(MapParseError, match="no image block"):
        decode(payload(position(1, *CHARGER)))


@pytest.mark.parametrize(
    "image_block",
    [image(b"", 0, 0), image(b"\x00\x01", WIDTH, HEIGHT)],
    ids=["empty", "short"],
)
def test_an_image_without_a_full_grid_is_a_parse_error(image_block):
    with pytest.raises(MapParseError, match="no drawable"):
        decode(payload(image_block))


def test_a_block_running_past_the_end_is_a_parse_error():
    with pytest.raises(MapParseError, match="runs past the end"):
        decode(payload(image(), path())[:-2])


def test_errors_share_the_map_error_root():
    with pytest.raises(MapError):
        decode(b"")
