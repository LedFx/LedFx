# Venues API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

A **venue** is a named group of virtuals with a grid of color pads. Activating a
pad recolors everything the venue's virtuals show, while their effects keep
running, until the override is cleared. A virtual belongs to one venue at most.

**Base URL:** `http://<host>:<port>/api/venues`

## Venue object

```json
{
  "id": "ven_5ctkat48hw",
  "name": "Main Stage",
  "virtual_ids": ["vrt_7k2m9x4qwe", "vrt_0c3r8t5hzn"],
  "paused": false,
  "color_pads": {
    "rows": 1,
    "cols": 2,
    "pads": [
      { "color": "#ff0000" },
      { "gradient": "linear-gradient(90deg, #00ff00 0%, #ff00ff 100%)" }
    ]
  }
}
```

- `id`: LedFx makes it when the venue is created. It says nothing about the name and
  never changes.
- `paused`: whether the [DMX Input](../howto/soundswitch_dmx.md) leaves the
  venue's virtuals alone. The two `GET` requests also say `dmx_mapped`: whether
  a DMX mapping controls the venue or one of its virtuals.
- `rows`, `cols`: 1 to 16 each.
- `pads`: one pad per cell, row by row. A pad has a `color` or a `gradient`; if it
  has both, the gradient is used. A pad with neither is white.

## Endpoints

| Request | Body | Does |
|---|---|---|
| `GET /api/venues` | | Lists the venues: `{"venues": [...]}` |
| `POST /api/venues` | `{"name": "Main Stage", "rows": 4, "cols": 4}` | Creates a venue without virtuals, its pads filled with a rainbow. `rows` and `cols` are optional and default to 4 |
| `GET /api/venues/{venue_id}` | | Returns one venue: `{"venue": {...}}` |
| `PUT /api/venues/{venue_id}` | `{"name": "...", "color_pads": {...}}` | Changes the name, the pads or both |
| `PUT /api/venues/{venue_id}` | `{"action": "add_virtual", "virtual_id": "vrt_7k2m9x4qwe"}` | Adds a virtual, which gets the color of the pad that is on. Fails if it is in another venue |
| `PUT /api/venues/{venue_id}` | `{"action": "remove_virtual", "virtual_id": "vrt_7k2m9x4qwe"}` | Removes a virtual and clears its override |
| `DELETE /api/venues/{venue_id}` | | Deletes the venue and clears its virtuals' overrides |
| `POST /api/venues/{venue_id}/override` | `{"pad_index": 0}` | Activates a pad. Pads are counted from 0, row by row |
| `DELETE /api/venues/{venue_id}/override` | | Clears the override |
| `PUT /api/venues/{venue_id}/pause` | `{"paused": true}` | Mutes the DMX Input for the venue's virtuals, and clears the override. `false` ends it |

`POST /api/venues`, and `PUT` for a venue and for its pause, return the venue under
`data.venue`. The answers to the other changes have only a message.

Failures are as [elsewhere in v1](api.md#requests-and-answers). A grid that is too big or a
pad color that can't be read is a 400. In safe mode venues can't be changed, but overrides still work.

### Changing the pads

To change pads, send `color_pads` with the whole `pads` list, one pad per cell.
**If `pads` is missing or has any other length, all pads are reset to the
rainbow** and the request still succeeds. That is how a grid is resized: send the
new `rows` and `cols`, and the custom pads are replaced.

## What an override recolors

- **Effects with a gradient setting** draw with the pad's color or gradient in
  place of their own gradient. Only the gradient is replaced. Colors the effect
  has settings of its own for stay as they are: the text of `texter2d` and
  `number` (unless the text uses the gradient), the peak marks of
  `equalizer2d`, the sparks of `power`, and the background color of any of
  these effects.
- **All other effects** are recolored after they are drawn. Each pixel keeps its
  brightness. A solid pad gives every pixel the pad's color; a gradient pad picks
  the color from the pixel's hue.

An override stays on when the virtual's effect changes. A virtual added to the
venue while a pad is on gets the color the others have at once. A pad that is
changed while it is on shows its new color when a pad is activated again. An
override is not saved, so a restart clears it.

A virtual that has no effect shows the color or gradient of the pad itself. One that is
switched off stays dark.
