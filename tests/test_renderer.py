"""Rendering tests: PNG structure, colors, border and layer filtering."""

from __future__ import annotations

import io

from PIL import Image

from map_fixtures import DEVICE_ID, GOLDEN_BLOB, MODEL
from xiaomi_vacuum_sdk import Layer, MapRenderer, Palette, RenderOptions

FLOOR = (92, 110, 84, 255)
OUTSIDE = (250, 249, 246, 0)
ROOM_3_COLOR = (186, 210, 206, 255)
ROOM_4_COLOR = (214, 196, 168, 255)
BORDER = 12


def render_image(**option_overrides):
    options = RenderOptions(**option_overrides)
    png = MapRenderer(options).render(GOLDEN_BLOB, model=MODEL, device_id=DEVICE_ID)
    return Image.open(io.BytesIO(png)).convert("RGBA")


def test_renders_png_with_default_border():
    image = render_image()
    assert image.size == (64 + BORDER * 2, 64 + BORDER * 2)


def test_border_zero_keeps_raw_dimensions():
    image = render_image(border=0)
    assert image.size == (64, 64)


def test_border_area_uses_outside_color():
    image = render_image()
    assert image.getpixel((5, 5)) == OUTSIDE
    assert image.getpixel((image.width - 5, image.height - 5)) == OUTSIDE


def test_grid_rows_are_flipped_and_colored():
    image = render_image(layers=frozenset())
    # Grid row 7 (all outside) is the top image row; grid row 1 is a wall run.
    assert image.getpixel((BORDER + 4, BORDER + 4)) == OUTSIDE
    assert image.getpixel((BORDER + 12, BORDER + 52)) == FLOOR  # grid (1, 1): wall, theme color
    assert image.getpixel((BORDER + 20, BORDER + 44)) == ROOM_3_COLOR  # grid (2, 2): room id 3
    assert image.getpixel((BORDER + 36, BORDER + 44)) == ROOM_4_COLOR  # grid (4, 2): room id 4
    assert image.getpixel((BORDER + 20, BORDER + 28)) == FLOOR  # grid (2, 4): free-space value 1


def test_vacuum_layer_draws_over_the_floor():
    bare = render_image(layers=frozenset())
    with_vacuum = render_image(layers=frozenset({Layer.VACUUM_POSITION}))
    # The vacuum sits at device (0, 0) -> grid (4, 4) -> image (32+B, 24+B).
    position = (BORDER + 32, BORDER + 24)
    assert bare.getpixel(position) != with_vacuum.getpixel(position)
    assert with_vacuum.getpixel(position) == (255, 254, 250, 255)


def test_charger_layer_draws_translucent_dock():
    with_charger = render_image(layers=frozenset({Layer.CHARGER}))
    bare = render_image(layers=frozenset())
    # The charger sits at device (-100, -100) -> grid (2, 2) -> image (16+B, 40+B).
    position = (BORDER + 16, BORDER + 40)
    assert with_charger.getpixel(position) != bare.getpixel(position)


def test_all_layers_change_the_image():
    bare = render_image(layers=frozenset())
    for layer in Layer:
        assert render_image(layers=frozenset({layer})).tobytes() != bare.tobytes(), layer


def test_custom_palette_changes_floor_color():
    image = render_image(palette=Palette(floor=(1, 2, 3)), layers=frozenset())
    assert image.getpixel((BORDER + 20, BORDER + 28)) == (1, 2, 3, 255)


def test_custom_palette_paints_the_border():
    image = render_image(palette=Palette(outside=(9, 9, 9, 255)), layers=frozenset())
    assert image.getpixel((5, 5)) == (9, 9, 9, 255)


def test_scale_one_keeps_native_dimensions():
    image = render_image(scale=1.0, border=0, layers=frozenset())
    assert image.size == (8, 8)


def test_render_map_returns_the_same_png_as_render():
    renderer = MapRenderer()
    rendered = renderer.render_map(GOLDEN_BLOB, model=MODEL, device_id=DEVICE_ID)
    assert rendered.png == renderer.render(GOLDEN_BLOB, model=MODEL, device_id=DEVICE_ID)


def test_render_map_exposes_the_parsed_map():
    rendered = MapRenderer().render_map(GOLDEN_BLOB, model=MODEL, device_id=DEVICE_ID)
    assert (rendered.map_data.width, rendered.map_data.height) == (8, 8)
    assert rendered.map_data.vacuum is not None


def test_render_map_coordinates_describe_the_served_image():
    options = RenderOptions(scale=4.0, border=5)
    rendered = MapRenderer(options).render_map(GOLDEN_BLOB, model=MODEL, device_id=DEVICE_ID)
    image = Image.open(io.BytesIO(rendered.png))
    coordinates = rendered.coordinates
    assert coordinates.scale == options.scale
    assert coordinates.offset == options.border
    assert coordinates.grid_height == rendered.map_data.height
    # The padded canvas is the scaled grid plus a border on every side.
    assert image.size == (
        int(rendered.map_data.width * options.scale) + options.border * 2,
        int(rendered.map_data.height * options.scale) + options.border * 2,
    )


def test_render_map_projects_the_vacuum_inside_the_image():
    rendered = MapRenderer().render_map(GOLDEN_BLOB, model=MODEL, device_id=DEVICE_ID)
    image = Image.open(io.BytesIO(rendered.png))
    x, y = rendered.coordinates.to_image(rendered.map_data.vacuum)
    assert 0 <= x < image.width
    assert 0 <= y < image.height


def _render_path(points):
    from dataclasses import replace

    from xiaomi_vacuum_sdk.map.blob_decryptor import BlobDecryptor
    from xiaomi_vacuum_sdk.map.payload_parser import MapPayloadParser

    map_data = MapPayloadParser().parse(BlobDecryptor().decrypt(GOLDEN_BLOB, MODEL, DEVICE_ID))
    renderer = MapRenderer(RenderOptions(layers=frozenset({Layer.PATH})))
    rendered = renderer.render_map_data(replace(map_data, path=tuple(points)))
    return Image.open(io.BytesIO(rendered.png)).convert("RGBA"), rendered.coordinates


def _midpoint(coordinates, start, end):
    (start_x, start_y), (end_x, end_y) = coordinates.to_image(start), coordinates.to_image(end)
    return round((start_x + end_x) / 2), round((start_y + end_y) / 2)


def test_path_layer_leaves_out_travel_legs():
    from xiaomi_vacuum_sdk import MapPoint

    cleaning_start, cleaning_end = MapPoint(-100, -100), MapPoint(0, -50)
    travel = MapPoint(50, 0, travel=True)
    image, coordinates = _render_path([cleaning_start, cleaning_end, travel])
    bare, _ = _render_path([])
    cleaning_leg = _midpoint(coordinates, cleaning_start, cleaning_end)
    travel_leg = _midpoint(coordinates, cleaning_end, travel)
    assert image.getpixel(cleaning_leg) != bare.getpixel(cleaning_leg)
    assert image.getpixel(travel_leg) == bare.getpixel(travel_leg)


def test_path_of_travel_points_only_draws_nothing():
    from xiaomi_vacuum_sdk import MapPoint

    image, _ = _render_path([MapPoint(-100, -100, travel=True), MapPoint(50, 0, travel=True)])
    bare, _ = _render_path([])
    assert image.tobytes() == bare.tobytes()
