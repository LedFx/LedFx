# Now Playing API

## Overview

The Now Playing API provides access to LedFx's centralized media playback state. It exposes the current track metadata, artwork reference, extracted gradient information, and service configuration.

The Now Playing Service is **provider-neutral** — it receives normalized metadata from any configured source (currently Sendspin) and presents a single unified view. Effects and other consumers remain unaware of which provider supplied the data.

**Base URL:** `http://<host>:<port>/api/now-playing`

### Key Concepts

- **Metadata**: Track title, artist, album, duration, and playback position from the active provider.
- **Artwork**: Album art stored as a managed asset at `assets/now_playing/now_playing.{ext}`, with automatic gradient extraction.
- **Gradients**: LED-optimized color gradients extracted from artwork in three variants (`led_safe`, `led_punchy`, `led_max`). These can be automatically applied to target virtuals.
- **Configuration**: Controls gradient application, track text display, and album art display behavior.

---

## Data Model

### Now Playing State

The GET response combines the current playback state with the service configuration.

```text
{
  "active_source_id": "sendspin",
  "metadata": { ... },
  "artwork": { ... },
  "selected_gradient_variant": "led_punchy",
  "current_gradient": "linear-gradient(90deg, rgb(180,40,20) 0%, rgb(220,160,50) 50%, rgb(40,80,160) 100%)",
  "updated_at": 1716000000.123,
  "config": { ... }
}
```

**Top-level Fields:**

| Field | Type | Description |
|-------|------|-------------|
| `active_source_id` | string \| null | Provider currently supplying metadata (e.g. `"sendspin"`). Null when no provider is active. |
| `metadata` | object \| null | Current track metadata. Null when no track is playing. |
| `artwork` | object \| null | Current artwork reference with gradient data. Null when no artwork is available. |
| `selected_gradient_variant` | string | Active gradient variant: `"led_safe"`, `"led_punchy"`, or `"led_max"`. |
| `current_gradient` | string \| null | Resolved CSS gradient string for the selected variant. Null when no artwork/gradients available. |
| `updated_at` | float \| null | Unix timestamp of the last state update. |
| `config` | object | Current service configuration (see Configuration section). |

### Metadata Object

```json
{
  "source_id": "sendspin",
  "title": "Midnight City",
  "artist": "M83",
  "album": "Hurry Up, We're Dreaming",
  "duration": 244.0,
  "position": 42.5,
  "playing": true,
  "track_id": "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9",
  "artwork_url": "https://i.scdn.co/image/ab67616d0000b273...",
  "artwork_hash": "a1b2c3d4e5f6g7h8",
  "updated_at": 1716000000.123
}
```

| Field | Type | Description |
|-------|------|-------------|
| `source_id` | string | Provider that supplied this metadata. |
| `title` | string \| null | Track title. |
| `artist` | string \| null | Track artist. |
| `album` | string \| null | Album name. |
| `duration` | float \| null | Track duration in seconds. Null when the provider does not say it, as with Sendspin. |
| `position` | float \| null | Playback position in seconds at `updated_at`. Only SMTC supplies it. |
| `playing` | bool \| null | Whether the track plays or is paused. Null when the provider does not say it. |
| `track_id` | string \| null | Provider-specific track identifier. |
| `artwork_url` | string \| null | Original artwork URL from the provider. |
| `artwork_hash` | string \| null | Hash for artwork change detection. |
| `updated_at` | float \| null | Unix timestamp when this metadata was last updated. |

### Artwork Object

```json
{
  "source_id": "sendspin",
  "url": "https://i.scdn.co/image/ab67616d0000b273...",
  "cache_key": "C:/Users/user/.ledfx/assets/now_playing/now_playing.jpg",
  "content_type": "image/jpeg",
  "hash": "a1b2c3d4e5f6g7h8",
  "width": 640,
  "height": 640,
  "gradients": {
    "led_safe": {
      "gradient": "linear-gradient(90deg, rgb(180,40,20) 0%, ...)"
    },
    "led_punchy": {
      "gradient": "linear-gradient(90deg, rgb(220,50,10) 0%, ...)"
    },
    "led_max": {
      "gradient": "linear-gradient(90deg, rgb(255,0,0) 0%, ...)"
    },
    "metadata": {
      "pattern": "interleaved",
      "has_dominant_background": true
    }
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `source_id` | string | Provider that supplied this artwork. |
| `url` | string \| null | Original artwork URL (null for byte-based artwork). |
| `cache_key` | string \| null | Absolute path to the stored artwork file. |
| `content_type` | string \| null | MIME type of the artwork image. |
| `hash` | string \| null | Content hash for change detection (SHA-256 prefix). |
| `width` | int \| null | Image width in pixels. |
| `height` | int \| null | Image height in pixels. |
| `gradients` | object \| null | Extracted gradient variants and extraction metadata. |

### Gradient Variants

Three LED-optimized gradient variants are extracted from each artwork image:

| Variant | Description |
|---------|-------------|
| `led_safe` | Closest to the source image colors. Conservative but accurate. |
| `led_punchy` | Enhanced saturation and contrast. Best default for physical LEDs. |
| `led_max` | Maximum saturation and vibrancy. High-impact but may be too aggressive. |

Each variant contains a `gradient` field with a CSS `linear-gradient(...)` string that can be used directly by LedFx effects.

### Configuration Object

```json
{
  "gradient": {
    "enabled": true,
    "variant": "led_punchy",
    "virtual_ids": []
  },
  "track_text": {
    "enabled": false,
    "duration": 8,
    "virtual_ids": [],
    "preset": ""
  },
  "album_art": {
    "enabled": false,
    "duration": 10,
    "virtual_ids": []
  }
}
```

#### Gradient Configuration

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | bool | `true` | Whether to apply extracted gradients to target virtuals on track change. |
| `variant` | string | `"led_punchy"` | Which gradient variant to use. One of: `led_safe`, `led_punchy`, `led_max`. |
| `virtual_ids` | array of strings | `[]` | Virtual IDs to target for gradient application. Empty array means all virtuals. |

#### Track Text Configuration

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | bool | `false` | Whether to switch the target virtual to the text effect on each track change. |
| `duration` | int | `8` | Duration in seconds before restoring the previous effect (0–60). A value of `0` means the effect change is permanent (no fallback restore). |
| `virtual_ids` | array of strings | `[]` | Target matrix virtual IDs for text display. |
| `preset` | string | `""` | Preset name to apply when switching to the text effect. Empty string uses the effect's default configuration. Can be a built-in LedFx preset or a user-defined preset for the texter effect |

#### Album Art Configuration

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | bool | `false` | Whether to switch the target virtual to the image effect on each artwork change. |
| `duration` | int | `10` | Duration in seconds before restoring the previous effect (0–60). A value of `0` means the effect change is permanent (no fallback restore). |
| `virtual_ids` | array of strings | `[]` | Target matrix virtual IDs for art display. |

---

## Endpoints

### Get Now Playing State

Returns the current playback state, artwork, gradients, and configuration.

**`GET /api/now-playing`**

**Success Response (bare response — no status wrapper):**

When a track is playing:
```json
{
  "active_source_id": "sendspin",
  "metadata": {
    "source_id": "sendspin",
    "title": "Midnight City",
    "artist": "M83",
    "album": "Hurry Up, We're Dreaming",
    "duration": 244.0,
    "position": 42.5,
    "track_id": null,
    "artwork_url": "https://example.com/art.jpg",
    "artwork_hash": "a1b2c3d4",
    "updated_at": 1716000000.123
  },
  "artwork": {
    "source_id": "sendspin",
    "url": "https://example.com/art.jpg",
    "cache_key": "/home/user/.ledfx/assets/now_playing/now_playing.jpg",
    "content_type": "image/jpeg",
    "hash": "a1b2c3d4",
    "width": 640,
    "height": 640,
    "gradients": {
      "led_safe": {
        "gradient": "linear-gradient(90deg, rgb(180,40,20) 0%, rgb(200,150,40) 50%, rgb(40,80,160) 100%)"
      },
      "led_punchy": {
        "gradient": "linear-gradient(90deg, rgb(220,50,10) 0%, rgb(240,180,20) 50%, rgb(20,60,200) 100%)"
      },
      "led_max": {
        "gradient": "linear-gradient(90deg, rgb(255,0,0) 0%, rgb(255,200,0) 50%, rgb(0,40,255) 100%)"
      },
      "metadata": {
        "pattern": "interleaved",
        "has_dominant_background": true
      }
    }
  },
  "selected_gradient_variant": "led_punchy",
  "current_gradient": "linear-gradient(90deg, rgb(220,50,10) 0%, rgb(240,180,20) 50%, rgb(20,60,200) 100%)",
  "updated_at": 1716000000.123,
  "config": {
    "gradient": {
      "enabled": true,
      "variant": "led_punchy",
      "virtual_ids": []
    },
    "track_text": {
      "enabled": false,
      "duration": 8,
      "virtual_ids": [],
      "preset":""
    },
    "album_art": {
      "enabled": false,
      "duration": 10,
      "virtual_ids": []
    }
  }
}
```

When no track is playing (idle state):
```json
{
  "active_source_id": null,
  "metadata": null,
  "artwork": null,
  "selected_gradient_variant": "led_punchy",
  "current_gradient": null,
  "updated_at": null,
  "config": {
    "gradient": {
      "enabled": true,
      "variant": "led_punchy",
      "virtual_ids": []
    },
    "track_text": {
      "enabled": false,
      "duration": 8,
      "virtual_ids": [],
      "preset":""
    },
    "album_art": {
      "enabled": false,
      "duration": 10,
      "virtual_ids": []
    }
  }
}
```

---

### Update Configuration

Updates the Now Playing configuration. Accepts a partial or full configuration object; unspecified sections retain their current values.

**`PUT /api/now-playing`**

**Request Body:**

Partial update (only gradient section):
```json
{
  "gradient": {
    "enabled": false,
    "variant": "led_max"
  }
}
```

Full update (all sections):
```json
{
  "gradient": {
    "enabled": true,
    "variant": "led_punchy",
    "virtual_ids": ["vrt_7k2m9x4qwe", "vrt_4n0q8s3tdb"]
  },
  "track_text": {
    "enabled": true,
    "duration": 5,
    "virtual_ids": ["vrt_9y5w1a7kcg"],
    "preset":""
  },
  "album_art": {
    "enabled": false,
    "duration": 10,
    "virtual_ids": []
  }
}
```

**Success Response:**
```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Now Playing configuration updated.",
    "data": {
      "gradient": {
        "enabled": true,
        "variant": "led_punchy",
        "virtual_ids": ["vrt_7k2m9x4qwe", "vrt_4n0q8s3tdb"]
      },
      "track_text": {
        "enabled": true,
        "duration": 5,
        "virtual_ids": ["vrt_9y5w1a7kcg"],
        "preset":""
      },
      "album_art": {
        "enabled": false,
        "duration": 10,
        "virtual_ids": []
      }
    }
  }
}
```

**Validation Error (HTTP 400):**

A pydantic validation failure is answered with HTTP 400. `errors` has one entry per
invalid value, each with pydantic's `type`, `loc`, `msg` and the rejected `input`. A section that is not an
object (for example `"gradient": "x"`) is also such an error, with `loc` `["gradient"]`.
```json
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "1 invalid value(s)"
  },
  "errors": [
    {
      "type": "less_than_equal",
      "loc": ["track_text", "duration"],
      "msg": "Input should be less than or equal to 60",
      "input": 90
    }
  ]
}
```

**Invalid JSON (HTTP 400):**
```json
{
  "status": "failed",
  "reason": "JSON decoding failed",
  "payload": {
    "type": "error",
    "reason": "Request body is not valid JSON"
  }
}
```

**Non-object body (HTTP 200):**
```json
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "Request body must be a JSON object"
  }
}
```

---

## Configuration Behavior

### Gradient Application

When `gradient.enabled` is `true` and a new artwork gradient is extracted, the service automatically applies the selected gradient variant to the target virtuals. This uses the same code path as the global effects API (`PUT /api/effects` with `apply_global` action):

- Resolves the CSS gradient string into color stops
- Samples color groups from the gradient
- Updates each active effect's gradient and color keys
- Persists the updated effect configurations

If `gradient.virtual_ids` is empty, all virtuals with active effects are targeted. If specific IDs are provided, only those virtuals are targeted.

Gradient effects save a `gradient_source` per effect and virtual:

- `auto` (the default, including for older configurations) follows the global settings above. A manual gradient edit remains visible until the next automatic update.
- `manual` keeps the saved gradient and ignores global updates.
- `album` displays the current artwork gradient regardless of global targeting, falling back to the saved gradient when artwork is unavailable.

The default `auto` is included in serialized effect configs so clients can detect support. Global gradient application is off by default.

### Partial Updates

The PUT endpoint supports section-level partial updates:

```json
{"gradient": {"enabled": false}}
```

This disables gradient application without affecting `track_text` or `album_art` configuration. Top-level sections omitted from the request are preserved as-is. Within each section, the update is also a partial-update merge: fields not included in the request retain their **current values** rather than being reset to schema defaults. For example, sending `{"track_text": {"enabled": true}}` merges with the existing `track_text` config, leaving `duration`, `virtual_ids`, and `preset` unchanged.

### Variant Switching

When the gradient `variant` is changed (e.g. from `led_punchy` to `led_max`), the service immediately re-resolves the gradient from the cached artwork metadata — no re-download or re-extraction needed. If gradient application is enabled, the new variant is applied to target virtuals.

---

## Events

The Now Playing Service fires the following LedFx events that frontends and other systems can subscribe to:

| Event | Fired When |
|-------|------------|
| `now_playing_track_changed` | Track identity changes (title, artist, album, or track_id). |
| `now_playing_metadata_changed` | Any metadata update (including position-only updates). |
| `now_playing_artwork_changed` | New artwork is downloaded and stored. |
| `now_playing_gradient_changed` | The resolved gradient string changes (new artwork or variant switch). |
| `now_playing_cleared` | The active provider is cleared (e.g. disconnected). |
| `song_detected` | The track changes, its cover arrives, or playback pauses, resumes or jumps. |

`song_detected` carries `title`, `artist`, `album`, `playing`, `duration`,
`position` with its `timestamp`, and `thumbnail`, the path of the cover for
`/api/assets/download`. LedFx does not send the position while a track plays
on: a client counts on from `position` and `timestamp`.

---

## Provider Integration

The Now Playing Service supports **Sendspin**, and the media players on this computer through **SMTC** (Windows) and **MPRIS** (Linux). LedFx reads those two only while the `now_playing_enabled` setting (`PUT /api/config`) is on; it is off by default. Sendspin is not behind that setting, and neither is **Spotify**: with its integration on, LedFx reads what Soloist, Spotify's speaker program, plays on this computer, and not what the account plays on another speaker. When connected to a Sendspin server, track metadata and artwork URLs are automatically forwarded to the Now Playing Service.

Sendspin provides:
- Track title, artist, album
- Native album covers (`artwork@v1`) and an optional fallback artwork URL

Provider integration is automatic — no additional configuration is required beyond connecting to a Sendspin server via the [Sendspin Servers API](sendspin_servers.md).

Sendspin artwork frames do not identify their track. LedFx treats the first
cover after track metadata as belonging to that track, even without a URL.
A cover before the first track, a replacement for an existing cover, or the
first frame after an explicit clear on a coverless track can precede the
next track's metadata. Its title and URL may arrive separately.
An unchanged URL can share a cover across tracks. A new URL without a
corresponding cover, or an explicit channel clear, enables HTTP fallback.

---

## Usage Examples

### Poll Current State

```bash
curl http://localhost:8888/api/now-playing
```

### Enable Gradient Application to Specific Virtuals

```bash
curl -X PUT http://localhost:8888/api/now-playing \
  -H "Content-Type: application/json" \
  -d '{
    "gradient": {
      "enabled": true,
      "variant": "led_punchy",
      "virtual_ids": ["vrt_7k2m9x4qwe", "vrt_4n0q8s3tdb"]
    }
  }'
```

### Disable Gradient Application

```bash
curl -X PUT http://localhost:8888/api/now-playing \
  -H "Content-Type: application/json" \
  -d '{"gradient": {"enabled": false}}'
```

### Switch to Maximum Saturation Variant

```bash
curl -X PUT http://localhost:8888/api/now-playing \
  -H "Content-Type: application/json" \
  -d '{"gradient": {"variant": "led_max"}}'
```

### Enable Track Text Display

```bash
curl -X PUT http://localhost:8888/api/now-playing \
  -H "Content-Type: application/json" \
  -d '{
    "track_text": {
      "enabled": true,
      "duration": 5,
      "virtual_ids": ["vrt_9y5w1a7kcg"]
      "preset":""
    }
  }'
```
