# Images and Cache APIs

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

LedFx keeps each picture that it gets from the web in `cache/images` in the config directory,
and doesn't ask for it again: a picture in the cache never gets too old. To get a new copy,
[refresh it](#refresh-image). The thumbnails of [`/api/assets/thumbnail`](assets.md) are kept
there too.

The cache holds at most 500 MB and 500 pictures. When it is full, the one that wasn't used for
the longest time goes. Other limits can be set in `config.json`, while LedFx is stopped:

```json
{
  "image_cache": {
    "max_size_mb": 500,
    "max_items": 500
  }
}
```

## Get Cache Statistics

`GET /api/cache/images`

The answer has no `status`, unless it failed.

```json
{
  "total_size": 52428800,
  "total_count": 45,
  "max_size": 524288000,
  "max_count": 500,
  "cache_policy": {
    "expiration": "none",
    "refresh": "explicit only",
    "eviction": "LRU when limits exceeded"
  },
  "entries": [
    {
      "url": "https://example.com/image.gif",
      "cached_at": "2026-12-15T10:30:00.332042+00:00",
      "last_accessed": "2026-12-20T14:20:00.104513+00:00",
      "access_count": 42,
      "file_size": 524288,
      "content_type": "image/gif",
      "width": 500,
      "height": 500,
      "format": "GIF",
      "n_frames": 24,
      "is_animated": true,
      "gradients": null
    }
  ]
}
```

- `total_size` and `max_size` are in bytes.
- `entries` has only the pictures from the web, the most used ones first. `total_size` and
  `total_count` count the thumbnails too.
- `content_type` is what the server said.
- `gradients`: the [gradients made from the picture](now_playing.md#gradient-variants), or
  `null`.

## Clear Cache

`DELETE /api/cache/images`

| Query | Removes | Answer |
|---|---|---|
| none | Everything | `{"cleared_count": 45, "freed_bytes": 52428800}` |
| `url=…` | The picture with this URL | `{"deleted": true, "cleared_count": 1}` |
| `url=…&all_variants=true` | The picture and all its thumbnails | `{"cleared_count": 3}` |

A picture in the [assets](assets.md) is not in the cache itself, but its thumbnails are. Its
URL there is `asset://` and its path, such as `asset://backgrounds/galaxy.jpg` or
`asset://builtin://flame.webp`:

```bash
curl -X DELETE "http://localhost:8888/api/cache/images?url=asset://backgrounds/galaxy.jpg&all_variants=true"
```

## Refresh Image

`POST /api/cache/images/refresh`

```bash
curl -X POST http://localhost:8888/api/cache/images/refresh \
  -d '{"url": "https://example.com/image.gif"}'
```

Gets the picture from the web again, puts it in place of the old copy, and then answers
`{"refreshed": true}`. If that fails, the `reason` starts with `"Failed to refresh URL"`, and
the old copy stays. The thumbnails stay as they are.

With `"all_variants": true`, it removes the picture and all its thumbnails, and gets nothing.
The answer is then `{"cleared_count": 3}`. Use this for an `asset://` URL: there is nothing to
get from the web.

## /api/get_gif_frames

`POST /api/get_gif_frames`

The frames of a GIF or another picture, each as a JPEG in base64.

```bash
curl -X POST http://localhost:8888/api/get_gif_frames \
  -d '{"path_url": "builtin://flame.webp"}'
```

```json
{
  "status": "success",
  "frame_count": 2,
  "frames": [
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsL...",
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsL..."
  ]
}
```

`path_url` is one of:

- an `http://` or `https://` URL. LedFx keeps the picture in the cache.
- a path in the user's [assets](assets.md), such as `backgrounds/galaxy.jpg`
- `builtin://` and the name of a picture that comes with LedFx
- the full path of a file in the config directory, or among the pictures that come with LedFx

LedFx takes GIF, PNG, JPEG, WebP, BMP, TIFF and ICO, by the ending of the name and by what is in
the file. A URL may have no ending.

| Limit | |
|---|---|
| Size of the file | 10 MB |
| Width × height | 16,777,216 pixels, such as 4096×4096 |
| Frames | 1000, and 268,435,456 pixels in all of them |
| Scans in a JPEG | 30 |
| Time to get it from the web | 30 seconds |

It gets nothing from the own computer or network: private, loopback and link-local addresses
are refused, and so are those where cloud servers keep their secrets.

Whatever is wrong with the picture, the `reason` is
`"Failed to open GIF image from: <path_url>"`. The log says more.
