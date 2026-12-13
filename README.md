# xiaomi-vacuum-sdk

[![Sponsor](https://img.shields.io/badge/Sponsor-%E2%9D%A4-db61a2?logo=githubsponsors&logoColor=white&style=for-the-badge)](https://github.com/sponsors/roquerodrigo)

Async Python SDK for Xiaomi MIoT robot vacuums: local control over the
encrypted MIoT UDP protocol, and rendering of the cloud map blob to PNG.

Built as a focused replacement for `python-miio` + `vacuum-map-parser-xiaomi`
covering exactly the surface a vacuum integration needs — no python-miio
device classes, no CLI, no device discovery. Reference models are the Xiaomi Robot
Vacuum X20 Max (`xiaomi.vacuum.d109gl`) and S20+ (`xiaomi.vacuum.b108gl`);
the API is model-agnostic and takes MIoT property/action addresses as input.

## Install

```bash
pip install xiaomi-vacuum-sdk
```

Requires Python >= 3.13. Runtime dependencies: `cryptography`, `pillow`.

## Local control

```python
from xiaomi_vacuum_sdk import ActionAddress, MiotClient, PropertyAddress

client = MiotClient(host="192.168.1.50", token="ffffffffffffffffffffffffffffffff")
try:
    info = await client.info()
    print(info.model, info.firmware_version)

    state = await client.get_properties(
        {
            "status": PropertyAddress(siid=2, piid=1),
            "battery_level": PropertyAddress(siid=3, piid=1),
        }
    )
    print(state)

    await client.call_action(ActionAddress(siid=2, aiid=1))
    await client.set_property(PropertyAddress(siid=7, piid=4), 1)
finally:
    await client.close()
```

Vacuums that predate MIoT, such as the first-generation `rockrobo.vacuum.v1`,
take named miIO commands over the same encrypted transport. `send` carries
one and returns the device's raw `result`:

```python
status = await client.send("get_status")  # [{"state": 8, "battery": 100, ...}]
await client.send("set_custom_mode", [60])
```

All calls are async-native (asyncio UDP transport, no threads). Errors form
a typed hierarchy rooted at `MiotError`:

- `MiotConnectionError` — network failure or response timeout.
- `MiotDeviceError` — the device answered with a non-zero error code
  (`code`, `message` attributes).
- `MiotAckTimeoutError` — the device accepted the command but never sent
  the ack (Xiaomi vacuums do this routinely while busy); a distinct type so
  callers can choose optimistic handling.

## Map rendering

```python
from xiaomi_vacuum_sdk import MapRenderer, RenderOptions

renderer = MapRenderer(RenderOptions())
png = renderer.render(blob, model="xiaomi.vacuum.d109gl", device_id="412345678")
```

`blob` is the encrypted map exactly as downloaded from the Xiaomi cloud
(`get_file_url` object storage). The renderer absorbs the format quirks —
model-derived AES key, optional `{"data": "<base64>"}` envelope, zlib
inflate — and returns finished PNG bytes. Rendering is CPU-bound and sync;
wrap it in an executor inside async applications.

`RenderOptions` controls palette, room colors, drawn layers, scale and
element sizes; every field has a sensible default.

When the caller also needs the map behind the image — to place overlays, or
to translate a click on the PNG back into device coordinates — use
`render_map`, which parses the blob once and hands back the geometry it drew
from:

```python
rendered = renderer.render_map(blob, model="xiaomi.vacuum.d109gl", device_id="412345678")

rendered.png          # the same bytes render() returns
rendered.map_data     # the parsed MapData: grid size, origin, resolution, features
rendered.coordinates  # the CoordinateSystem that projection used

x, y = rendered.coordinates.to_image(rendered.map_data.vacuum)
device_point = rendered.coordinates.to_device(x, y)  # a MapPoint, in millimeters
```

`CoordinateSystem.to_device` is the exact inverse of `to_image`, so consumers
never have to reimplement the scale, border and Y-flip the renderer applied.

### Dreame-built models

Dreame-built vacuums sold under the Xiaomi brand (e.g. the X20+,
`xiaomi.vacuum.c102gl`) store a different map format in the cloud: a
url-safe base64 zlib frame (pixel grid plus a JSON trailer), optionally in a
saved-map envelope. Decode it with `DreameMapDecoder`, then draw it with the
same renderer:

```python
from xiaomi_vacuum_sdk import DreameMapDecoder, MapRenderer

map_data = DreameMapDecoder().decode(blob)
rendered = MapRenderer().render_map_data(map_data)

map_data.segments  # (MapSegment(id=1, name="Living room", room_type=0), ...)
```

The segment ids are the ones the vacuum's room-clean command takes. Every
segment is listed; `name` is empty for one the user never named (the app
shows those as "Room N"). Encrypted
Dreame frames (a `,<key>` suffix) are not supported yet and raise
`MapDecryptError`.

### Roborock-built models

Roborock-built vacuums sold under the Xiaomi brand (e.g. the first-generation
`rockrobo.vacuum.v1`) upload a gzip stream of the Roborock `rr` binary format:
a file header, then typed blocks for the image, the charger, the robot, the
path, the cleaned zones, the no-go and no-mop areas and the virtual walls.
Decode it with `RoborockMapDecoder`, then draw it with the same renderer:

```python
from xiaomi_vacuum_sdk import MapRenderer, RoborockMapDecoder

map_data = RoborockMapDecoder().decode(blob)
rendered = MapRenderer().render_map_data(map_data)
```

The image is a grid of 50 mm cells. At the default scale of 8, each cell
becomes 8 x 8 output pixels and the path, robot and charger are drawn as
vectors at that resolution, so the output stays sharp where a 1:1 render of
the grid would show 50 mm steps. Rooms painted in the image (newer firmware)
become unnamed segments; their names are not part of the blob. Blocks with
no render layer (go-to paths, obstacles, carpets) are skipped.

The format is the one read by Piotr Machowski's
[vacuum-map-parser-roborock](https://github.com/PiotrMachowski/Python-package-vacuum-map-parser-roborock)
(Apache-2.0), which Xiaomi Cloud Map Extractor uses. `RoborockMapDecoder` is a
separate implementation; its tests pin values cross-checked against that
parser.

## Support

This SDK is built and maintained on personal time, on hardware bought for the purpose. If it is useful to you, consider [sponsoring the work](https://github.com/sponsors/roquerodrigo) — it keeps the devices, the testing and the releases coming.

## License

MIT.
