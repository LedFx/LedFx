# Assets API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

Assets are pictures that effects, scenes and playlists show. There are two kinds:

- The user's, in the folder `assets` of LedFx's configuration folder. The client chooses the
  folders in it. [Pictures and GIFs](../settings/pictures.md) is the page for users.
- LedFx's own, which can't be changed.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/assets` | [List the user's assets](#get-apiassets) |
| GET | `/api/assets_fixed` | [List LedFx's own](#get-apiassets_fixed) |
| POST | `/api/assets` | [Upload a picture](#post-apiassets) |
| DELETE | `/api/assets` | [Delete a picture](#delete-apiassets) |
| GET, POST | `/api/assets/download` | [Get a picture](#apiassetsdownload) |
| GET, POST | `/api/assets/thumbnail` | [Get a small version of a picture](#apiassetsthumbnail) |

Most failures have HTTP 200, so look at `status`: see
[Requests and answers](api.md#requests-and-answers). That is so also where a
picture is the answer to a request that worked: look at the `Content-Type`. HTTP 400 is for a
body that is not valid JSON, and HTTP 500 for an asset that LedFx can't read or decode.

## Paths

| Picture | Path | Example |
|---------|------|---------|
| The user's | in the folder `assets` | `backgrounds/galaxy.jpg` |
| LedFx's own | `builtin://` and the path from its list | `builtin://flame.webp` |
| From the web | its URL | `https://example.com/image.gif` |

Uploading and deleting take only the first kind. `download` and `thumbnail` take all three.
LedFx keeps a copy of a picture from the web: the [cache page](cache.md) says how, and which
addresses it refuses.

A path has to stay in its folder. Absolute paths and paths that lead out of it with `..` or a
link are refused.

## GET `/api/assets`

Returns the user's assets, sorted by path. The answer has no `status`.

```json
{
  "assets": [
    {
      "path": "backgrounds/galaxy.jpg",
      "size": 234567,
      "modified": "2026-11-28T14:22:15.019292+00:00",
      "width": 1920,
      "height": 1080,
      "format": "JPEG",
      "n_frames": 1,
      "is_animated": false,
      "gradients": {
        "led_safe": { "gradient": "linear-gradient(90deg, rgb(0,40,200) 0%, rgb(0,40,200) 100%)" },
        "led_punchy": { "gradient": "linear-gradient(90deg, rgb(0,40,200) 0%, rgb(0,40,200) 100%)" },
        "led_max": { "gradient": "linear-gradient(90deg, rgb(0,62,215) 0%, rgb(0,62,215) 100%)" },
        "metadata": { "pattern": "interleaved", "has_dominant_background": true }
      }
    }
  ]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `path` | string | The path in the folder, with `/` between its parts. |
| `size` | integer | The size of the file in bytes. |
| `modified` | string | When the file was last changed, in UTC (ISO 8601). |
| `width`, `height` | integer | In pixels. `0` when LedFx can't read the picture. |
| `format` | string or null | `PNG`, `JPEG`, `GIF`, `WEBP`, `BMP`, `TIFF` or `ICO`. `null` when LedFx can't read the picture. |
| `n_frames` | integer | `1` for a picture that doesn't move. |
| `is_animated` | boolean | Whether it has more than one frame. |
| `gradients` | object or null | Gradients made of its colors: see [the variants](now_playing.md#gradient-variants). `metadata` says how they were made, and has more fields than shown here. |

## GET `/api/assets_fixed`

Returns LedFx's own assets in the same form. `path` has no `builtin://`: put it in front to use
the picture.

## POST `/api/assets`

Uploads a picture as `multipart/form-data`. A picture that has the same path is replaced.

| Field | Description |
|-------|-------------|
| `file` | The picture. |
| `path` | Where to store it, such as `icons/led.png`. Folders that are missing are made. |

```bash
curl -X POST http://localhost:8888/api/assets \
  -F "file=@/path/to/image.png" -F "path=icons/led.png"
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Asset uploaded: icons/led.png"
  },
  "data": {
    "path": "icons/led.png"
  }
}
```

LedFx takes:

- names that end in `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.bmp`, `.tiff`, `.tif` or `.ico`.
  For PNG, JPEG, GIF and WebP, the ending has to be that of the picture's format.
- files up to 10 MB
- pictures up to 16,777,216 pixels, such as 4096 × 4096
- animations up to 1000 frames, and 268,435,456 pixels in all frames together
- JPEGs with up to 30 scans

A name that means something else to Windows, such as `CON.png` or one with a colon, is
refused on every system. So are names that start with `.asset_`.

A JPEG or WebP photo that the camera marked as turned (EXIF) is stored upright, without the
camera's notes.

## DELETE `/api/assets`

Deletes one of the user's assets, and the folders that this leaves empty. `path` is a query
parameter, or in a JSON body.

```bash
curl -X DELETE "http://localhost:8888/api/assets?path=icons/led.png"
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Asset deleted: icons/led.png"
  },
  "data": {
    "deleted": true,
    "path": "icons/led.png"
  }
}
```

## `/api/assets/download`

Returns the file of a picture. GET takes [`path`](#paths) as a query parameter, and POST in a
JSON body.

```bash
curl "http://localhost:8888/api/assets/download?path=builtin://flame.webp" --output flame.webp

curl -X POST http://localhost:8888/api/assets/download \
  -H "Content-Type: application/json" \
  -d '{"path": "icons/led.png"}' \
  --output led.png
```

A failure looks like this:

```json
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "Asset not found: icons/led.png"
  }
}
```

## `/api/assets/thumbnail`

Returns a picture in another size, with its proportions kept. A smaller picture is enlarged.
GET takes query parameters, and POST a JSON body.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `path` | string | required | See [Paths](#paths). |
| `size` | integer | `128` | In pixels, from 16 to 512. |
| `dimension` | string | `max` | What gets that size: `width`, `height`, or `max` for the longer side. |
| `animated` | boolean | `true` | `false` gives the first frame of an animation. |
| `force_refresh` | boolean | `false` | `true` makes the thumbnail again, in place of the one that LedFx kept. |

The answer is a WebP (`image/webp`) for an animation, see-through where the picture is.
Otherwise it is a PNG (`image/png`), on black where the picture is see-through.

```bash
curl "http://localhost:8888/api/assets/thumbnail?path=builtin://flame.webp&size=64" \
  --output small-flame.webp

curl -X POST http://localhost:8888/api/assets/thumbnail \
  -H "Content-Type: application/json" \
  -d '{"path": "backgrounds/galaxy.jpg", "size": 256, "dimension": "width"}' \
  --output galaxy.png
```

LedFx keeps the thumbnails in the [image cache](cache.md). Those of an asset go when it is
replaced or deleted over the API.
