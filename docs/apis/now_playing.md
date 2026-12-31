# Now Playing API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

LedFx knows which track plays, and can show it on the lights: the colors of the cover, artist
and title, or the cover itself. This page is about reading what plays and changing these
settings. [Now playing](../settings/now_playing.md) is the page for users.

What plays comes from Sendspin, Spotify, Music Assistant, or the media players on LedFx's
computer. LedFx reads those players only while the setting `now_playing_enabled` is on. It is
off by default, and `PUT /api/config` changes it. [Who says what
plays](../settings/now_playing.md#who-says-what-plays) tells which source comes first.

Most failures have HTTP 200, so look at `status`: see
[Requests and answers](api.md#requests-and-answers).

## GET `/api/now-playing`

Returns what plays, and the settings. The answer has no `status`.

```json
{
  "active_source_id": "sendspin",
  "metadata": {
    "source_id": "sendspin",
    "title": "Midnight City",
    "artist": "M83",
    "album": "Hurry Up, We're Dreaming",
    "track_id": null,
    "artwork_url": "https://example.com/art.jpg",
    "artwork_hash": null,
    "position": 42.5,
    "duration": 244.0,
    "playing": true,
    "updated_at": 1798195237.947
  },
  "artwork": {
    "source_id": "sendspin",
    "url": "https://example.com/art.jpg",
    "cache_key": "/home/user/.ledfx/assets/now_playing/now_playing.jpg",
    "content_type": "image/jpeg",
    "hash": "e7b2e3f706e72b7a",
    "width": 640,
    "height": 640,
    "gradients": {
      "led_safe": { "gradient": "linear-gradient(90deg, rgb(180,40,20) 0%, rgb(40,80,160) 100%)" },
      "led_punchy": { "gradient": "linear-gradient(90deg, rgb(220,50,10) 0%, rgb(20,60,200) 100%)" },
      "led_max": { "gradient": "linear-gradient(90deg, rgb(255,0,0) 0%, rgb(0,40,255) 100%)" },
      "metadata": { "pattern": "interleaved", "has_dominant_background": true }
    }
  },
  "selected_gradient_variant": "led_punchy",
  "current_gradient": "linear-gradient(90deg, rgb(220,50,10) 0%, rgb(20,60,200) 100%)",
  "updated_at": 1798195237.961,
  "config": {
    "gradient": {
      "enabled": false,
      "variant": "led_punchy",
      "virtual_ids": []
    },
    "track_text": {
      "enabled": false,
      "duration": 60,
      "virtual_ids": [],
      "preset": ""
    },
    "album_art": {
      "enabled": false,
      "duration": 10,
      "virtual_ids": []
    }
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `active_source_id` | string or null | Where it comes from: `sendspin`, `spotify`, `music_assistant`, `smtc` (players on Windows) or `mpris` (players on Linux). |
| `metadata` | object or null | [The track](#the-track). |
| `artwork` | object or null | [The cover](#the-cover). |
| `selected_gradient_variant` | string | The same as `config.gradient.variant`. |
| `current_gradient` | string or null | The cover's gradient in that variant. |
| `updated_at` | number or null | When the track or the cover last changed or was reported again (Unix time). |
| `config` | object | [The settings](#the-settings). |

While nothing plays, `active_source_id`, `metadata`, `artwork`, `current_gradient` and
`updated_at` are `null`.

### The track

A field is `null` when the source doesn't tell it.

| Field | Type | Description |
|-------|------|-------------|
| `source_id` | string | The same as `active_source_id`. |
| `title`, `artist`, `album` | string or null | |
| `track_id` | string or null | The source's own id of the track, such as `spotify:track:…`. |
| `artwork_url` | string or null | The cover's address, as the source gives it. |
| `artwork_hash` | null | Always `null`. The cover has a `hash`. |
| `position` | number or null | Where the track was at `updated_at`, in seconds. |
| `duration` | number or null | Its length in seconds. |
| `playing` | boolean or null | `false` while it is paused. |
| `updated_at` | number | When the source last reported it (Unix time). |

### The cover

| Field | Type | Description |
|-------|------|-------------|
| `source_id` | string | The source of the track that it belongs to. |
| `url` | string or null | Where it was downloaded. `null` when the source sent the picture itself. |
| `cache_key` | string | The path of its file on LedFx's computer. A client gets the picture from [`/api/assets/download`](assets.md#apiassetsdownload), with `now_playing/` and the file's name as `path`. |
| `content_type` | string | Its MIME type. |
| `hash` | string | Changes with the picture. |
| `width`, `height` | integer or null | In pixels. |
| `gradients` | object or null | Its [gradients](#gradient-variants). `metadata` in it says how they were made, and has more fields than shown above. |

### Gradient variants

| Variant | Colors |
|---------|--------|
| `led_safe` | Those of the picture, unchanged. |
| `led_punchy` | More saturated. |
| `led_max` | The most saturated, and dark ones made brighter. |

Each has a `gradient`, a CSS `linear-gradient(...)` that the gradient setting of an effect takes.

## PUT `/api/now-playing`

Changes the settings. Send only what is to change: the other sections, and the other fields of
a section, stay as they are.

```bash
curl -X PUT http://localhost:8888/api/now-playing \
  -H "Content-Type: application/json" \
  -d '{
    "gradient": { "enabled": true, "variant": "led_max" },
    "track_text": {
      "enabled": true,
      "duration": 5,
      "virtual_ids": ["vrt_9y5w1a7kcg"]
    }
  }'
```

The answer has all settings:

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Now Playing configuration updated."
  },
  "data": {
    "gradient": {
      "enabled": true,
      "variant": "led_max",
      "virtual_ids": []
    },
    "track_text": {
      "enabled": true,
      "duration": 5,
      "virtual_ids": ["vrt_9y5w1a7kcg"],
      "preset": ""
    },
    "album_art": {
      "enabled": false,
      "duration": 10,
      "virtual_ids": []
    }
  }
}
```

An unknown field in a section is refused with HTTP 400. An unknown section is ignored.

## The settings

### `gradient`

Gives running effects the colors of the cover.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | boolean | `false` | Whether effects take the gradient when it changes. |
| `variant` | string | `"led_punchy"` | One of the [variants](#gradient-variants). |
| `virtual_ids` | array | `[]` | The virtuals whose effects take it. Empty means all. |

When the cover changes, LedFx writes the gradient into the running effects that have one, and
colors from it into the color settings of running effects, such as `color_lows`. This is saved. A new `variant` counts at once
for the cover that shows. Switching `enabled` on counts from the next change of the gradient.

An effect with a gradient can do it differently, with its own setting `gradient_source`:

| `gradient_source` | What the effect does |
|-------------------|----------------------|
| `auto` | The default. Follows the settings above. |
| `manual` | Keeps its own gradient. |
| `album` | Always shows the cover's gradient, also with `enabled` off. Without a cover it shows its own. |

### `track_text`

Runs artist, album and title across the virtuals when the track changes, with the effect
`texter2d`.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | boolean | `false` | |
| `duration` | integer | `60` | After how many seconds the virtual goes back to what it did, from 0 to 60. With `0` the text stays until another effect starts. |
| `virtual_ids` | array | `[]` | The virtuals to show it on. Empty means none. |
| `preset` | string | `""` | The id of a preset of `texter2d`, LedFx's own or the user's. `""` gives the effect's default settings. |

### `album_art`

Shows the cover on the virtuals when it changes, with the effect `imagespin`.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | boolean | `false` | |
| `duration` | integer | `10` | As for `track_text`. |
| `virtual_ids` | array | `[]` | The virtuals to show it on. Empty means none. |

Both work only while LedFx listens to its audio input. These effects are not saved: after a
restart, the virtual has its own effect again.

## Events

A client can [subscribe](websocket.md#event-subscriptions) to these events of the websocket:

| Event | Sent when | Fields |
|-------|-----------|--------|
| `now_playing_track_changed` | another track plays: `title`, `artist`, `album` or `track_id` is different | `source_id`, `title`, `artist`, `album` |
| `now_playing_metadata_changed` | the track or its `artwork_url` changed, but not for a new `position` alone | `source_id`, `metadata` ([the track](#the-track)) |
| `now_playing_artwork_changed` | there is another cover, or none any more | `source_id`, `artwork` ([the cover](#the-cover), or `{}` for none) |
| `now_playing_gradient_changed` | `current_gradient` changed | `source_id`, `gradient` (can be `null`), `variant` |
| `now_playing_cleared` | the source that showed has gone | `source_id` |
| `song_detected` | the track changes, its cover arrives, or playback pauses, resumes or jumps | see below |

`song_detected` has `title`, `artist`, `album`, `playing`, `duration`, `position` with its
`timestamp`, and `thumbnail`, the path of the cover for
[`/api/assets/download`](assets.md#apiassetsdownload). It is not sent for a track without a
title. A client can cause one too: see [Send the song](websocket.md#send-the-song). LedFx doesn't send the position while a track plays on: a client counts on from
`position` and `timestamp`.
