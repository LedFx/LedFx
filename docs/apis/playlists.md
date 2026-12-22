# Playlists API

**Scope:** This document defines the *Playlists* REST API only. It assumes Scenes already exist and are addressable by `scene_id`.

**Base URL:** `http://<host>:<port>/api/playlists`

---

## Overview

A **Playlist** is an ordered collection of **scene references** (by `scene_id`) with per-item (or default) durations. When started, the backend activates each scene in sequence (or randomized order) and schedules the next activation after its duration. A single playlist may be active at a time.

**Core capabilities:**
- Create, replace, delete any number of playlists
- Start/stop/pause/resume playback
- Shuffle (random) order and sequential playback
- Per-item durations, default duration and jitter multipliers
- Immediate **bump** `next` and `prev` scene (bypassing timeout)
- Randomized order per cycle while ensuring each item plays once per cycle

---

## Data Model

### Playlist Object

```json
{
  "id": "pls_4h8n2vq6ya",
  "name": "Evening Cycle",
  "items": [
    { "scene_id": "scn_0b5k7n1tqd",   "duration_ms": 30000 },
    { "scene_id": "scn_9z3e6m2jwr", "duration_ms": 45000 },
    { "scene_id": "scn_6v0x4c8hsa" }
  ],
  "default_duration_ms": 30000,
  "mode": "sequence",
  "timing": {
    "jitter": {
      "enabled": true,
      "factor_min": 0.5,
      "factor_max": 2.0
    }
  },
  "tags": ["ambient", "night"],
  "image": null
}
```

**Field semantics**
- `id` *(string)*: Stable identifier that LedFx makes (`pls_` and ten random characters).
- `name` *(string)*: Human-readable title.
- `items[*]` *(array of objects)*:
  - `scene_id` *(string, required)*: Existing scene identifier.
  - `duration_ms` *(int, optional)*: Overrides default duration for this item.
  - **Empty list**: If `items` is an empty array `[]`, the playlist will dynamically resolve to all available scenes at start time. This allows a "play all scenes" playlist that automatically includes new scenes without manual updates. A scene made while it plays joins at the next start.
- `default_duration_ms` *(int, optional)*: Used when an item omits `duration_ms`. If both are absent, the server enforces a minimum/default behavior (implementation enforces a minimum of 500ms per item).
- `mode` *(string)*: `"sequence"` (in order) or `"shuffle"` (randomized once per cycle).
- `timing.jitter.enabled` *(bool, optional)*: Toggle per-transition duration randomization.
- `timing.jitter.factor_min` / `factor_max` *(float, optional)*: Multiplicative range applied to the base duration (e.g., `0.5 ... 2.0`).
- `tags`, `image` *(optional)*: UI/use-case metadata.

### Runtime State (Ephemeral)

```json
{
  "active_playlist": "pls_4h8n2vq6ya",
  "index": 1,
  "order": [0, 2, 1],
  "scenes": ["scn_0b5k7n1tqd", "scn_6v0x4c8hsa", "scn_9z3e6m2jwr"],
  "scene_id": "scn_6v0x4c8hsa",
  "mode": "sequence",
  "paused": false,
  "remaining_ms": 12000,
  "effective_duration_ms": 45000,
  "timing": { "jitter": { "enabled": true, "factor_min": 0.5, "factor_max": 2.0 } }
}
```

- `order`: The concrete play order for the current cycle.
- `scenes`: An array of `scene_id` strings in the same order as `order`. This lets clients display the upcoming scenes without remapping indices.
- `remaining_ms`: Time left for the currently active item.
 - `mode`: Effective playback mode for the running session (`"sequence"` or `"shuffle"). If a runtime `mode` override was provided at start, that value is returned here; otherwise the stored playlist `mode` is shown.

---

## Endpoints Summary

| Method | Path                          | Purpose                                |
|-------:|-------------------------------|----------------------------------------|
|  POST  | `/api/playlists`              | Create or replace (upsert) a playlist  |
|   PUT  | `/api/playlists`              | Control/mutate an existing playlist    |
| DELETE | `/api/playlists`              | Delete a playlist (legacy, requires JSON body) |
| DELETE | `/api/playlists/{id}`         | Delete a playlist (RESTful)            |
|   GET  | `/api/playlists`              | List all playlists                     |
|   GET  | `/api/playlists/{id}`         | Get playlist details                   |


**Conventions**
- `Content-Type: application/json` for request bodies.
- Responses are snackbar-friendly and follow LedFx standard format:
  - Success: `{"status":"success", ...}` or with snackbar: `{"status":"success", "payload":{"type":"success", "reason":"message"}}`
  - Error: `{"status":"failed", "payload":{"type":"error", "reason":"message"}}`
- Status codes: `200 OK` for success and for other failures (to ensure snackbar functionality works). Pydantic validation failures on POST and PUT are `400 Bad Request` with an `errors` array (see below).

---

## POST `/api/playlists` - Create/Replace (Upsert)

Creates a new playlist, or replaces the one with this `id`. An `id` that no
playlist has is refused.

A change to the playlist that is playing counts at once:

- The current scene plays on while it is still in the list, wherever it moved. A new duration counts from when it began; when that is over already, the next scene starts.
- When the current scene is no longer in the list, the next one that still is starts.
- An empty `items` plays every scene from then on.
- In shuffle mode, what has played this round doesn't come again before the next one. New scenes are mixed into what is to come.
- A paused playlist stays paused, and the lights stay as they are.
- A `mode` or `timing` given at the start holds until the stop, or until the playlist's own `mode` or `timing` changes.

A deleted scene leaves the playing playlist in the same way.

### Request Body

```json
{
  "id": "pls_4h8n2vq6ya",                  // only to replace a playlist; leave out for a new one
  "name": "Evening Cycle",
  "items": [
    { "scene_id": "scn_0b5k7n1tqd",   "duration_ms": 30000 },
    { "scene_id": "scn_9z3e6m2jwr", "duration_ms": 45000 },
    { "scene_id": "scn_6v0x4c8hsa" }
  ],
  "default_duration_ms": 30000,
  "mode": "sequence",
  "timing": { "jitter": { "enabled": true, "factor_min": 0.5, "factor_max": 2.0 } },
  "tags": ["ambient", "night"],
  "image": null
}
```

### Validation Rules
- `name`: required
- `items`: array (may be empty); each item must have a `scene_id`.
- `duration_ms` and `default_duration_ms`: integers - **500** ms recommended minimum.

### Responses

**200 OK**
```json
{
  "status": "success",
  "data": {
    "playlist": { /* saved playlist */ }
  }
}
```

**400 Bad Request (validation error)**

`errors` has one entry per invalid value, with pydantic's `type`, `loc`, `msg` and the rejected `input`. For example, a missing `scene_id` on the first item:
```json
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "1 invalid value(s)"
  },
  "errors": [
    {
      "type": "missing",
      "loc": ["items", 0, "scene_id"],
      "msg": "Field required",
      "input": {"duration_ms": 5000}
    }
  ]
}
```

---

## PUT `/api/playlists` — Control / Mutate

Action-based controller for playlists. Actions are divided into two categories:

### Playlist Selection Actions (require `id`)

These actions need to specify which playlist to operate on:

```json
{ "id": "pls_4h8n2vq6ya", "action": "start" }
```

- `start` — Starts the specified playlist; stops any currently active playlist first.

You may optionally include a `mode` field with the `start` action to temporarily override the playlist's configured playback mode for this run only. The allowed values are `"sequence"` or `"shuffle"`. This override does not persist to the stored playlist — it only affects order generation for the started session.

```json
{ "id": "pls_4h8n2vq6ya", "action": "start", "mode": "shuffle" }
```

- `start` — Starts the specified playlist; stops any currently active playlist first. Optionally accepts `mode: "sequence"|"shuffle"` to override the playlist's stored mode for the runtime session.

You may also pass a `timing` object with the `start` action to temporarily override timing settings for the running session. The timing object follows the same shape as the playlist `timing` field (for example, enabling jitter and setting factor_min/factor_max). The runtime timing override is applied only for the active session and is not persisted to the stored playlist.

```json
{ "id": "pls_4h8n2vq6ya", "action": "start", "timing": { "jitter": { "enabled": true, "factor_min": 0.5, "factor_max": 1.5 } } }
```

You can also explicitly disable jitter at start (overrides stored playlist timing):

Pass an empty timing object to clear/override timing (no jitter):

```json
{ "id": "pls_4h8n2vq6ya", "action": "start", "timing": {} }
```

- `start` — Starts the specified playlist; stops any currently active playlist first. Optionally accepts `mode: "sequence"|"shuffle"` and `timing: { ... }` to override the playlist's stored mode/timing for the runtime session.

### Active Playlist Controls (no `id` required)

These actions operate on the currently active playlist and don't require an `id`:

```json
{ "action": "stop" }
```

- `stop` — Stops the currently active playlist and clears active state.
- `pause` — Pauses the currently active playlist.
- `resume` — Resumes the currently paused playlist.
- `next` — Immediately advances to next item in the active playlist.
- `prev` — Goes to previous item in the active playlist.
- `state` — Returns the runtime state of the active playlist.

---

## DELETE `/api/playlists` — Delete (Legacy)

Stops the playlist if active, then deletes it. Requires JSON body with playlist ID.

### Body
```json
{ "id": "pls_4h8n2vq6ya" }
```

### Responses
**200 OK (success)** — playlist deleted.
**200 OK (failed)** — playlist not found error envelope.

---

## DELETE `/api/playlists/{id}` — Delete (RESTful)

Stops the playlist if active, then deletes it. The playlist ID is specified in the URL path.

### Responses
**200 OK (success)** — playlist deleted.
**200 OK (failed)** — playlist not found error envelope.

### Example
```bash
curl -X DELETE http://localhost:8888/api/playlists/pls_4h8n2vq6ya
```

---

## GET `/api/playlists` — List

**200 OK**
```json
{ "playlists": { "pls_4h8n2vq6ya": { "id": "pls_4h8n2vq6ya", "name": "Evening Cycle", "items": [] } } }
```

---

## GET `/api/playlists/{id}` — Details

**200 OK**
```json
{ "status": "success", "data": { "playlist": { "id": "pls_4h8n2vq6ya", "name": "Evening Cycle", "items": [] } } }
```

**200 OK (failed)** — playlist not found envelope.


## Message Sequence Charts

### Starting and Monitoring a Playlist

Below is a message sequence chart (Mermaid syntax) for starting and monitoring a playlist called "My Playlist" (shuffle mode, 4 scenes) using REST APIs and WebSocket events.

```mermaid
sequenceDiagram
    participant Client
    participant Backend

    Client->>Backend: PUT /api/playlists id=My Playlist action=start
    Backend-->>Client: playlist_started

    Note over Client: On playlist_started - request state to get scenes order
    Client->>Backend: PUT /api/playlists action=state
    Backend->>Client: Playlist state scenes order and index

    loop For each scene advance
        Backend-->>Client: playlist_advanced index
        alt If index == 0 new cycle
            note over Backend: Shuffle mode generates a new scenes order
            note over Client: Index hitting zero means read scenes order again
            Client->>Backend: PUT /api/playlists action=state
            Backend->>Client: Playlist state new scenes order
        end
    end

    Backend-->>Client: playlist_stopped
```

---

## Examples (cURL)

**Create**

The answer has the new playlist's `id`, which the other requests need. To replace
a playlist, send the same with its `"id"`.
```bash
curl -X POST http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{
    "name":"Evening Cycle",
    "items":[
      { "scene_id":"scn_0b5k7n1tqd",   "duration_ms":30000 },
      { "scene_id":"scn_9z3e6m2jwr", "duration_ms":45000 },
      { "scene_id":"scn_6v0x4c8hsa" }
    ],
    "default_duration_ms":30000,
    "mode":"sequence"
  }'
```

**Start playlist**
```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{ "id":"pls_4h8n2vq6ya", "action":"start" }'
```

**Start playlist with runtime-only mode override (shuffle)**
```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{ "id":"pls_4h8n2vq6ya", "action":"start", "mode":"shuffle" }'
```

**Bump to next (bypass timeout)**
```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{ "action":"next" }'
```

**Pause active playlist**
```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{ "action":"pause" }'
```

**Resume active playlist**
```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{ "action":"resume" }'
```

**Stop active playlist**
```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{ "action":"stop" }'
```

---

## Validation (pydantic models)

Stored playlists are validated by these models from `ledfx/configuration/models.py`. `CoercedFloat` accepts numbers and numeric strings. Models with `extra="allow"` keep unknown keys.

```python
class PlaylistItem(LedFxModel):
    scene_id: str
    duration_ms: int | None = Field(None, ge=500)  # omitted when unset


class Jitter(LedFxModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    factor_min: CoercedFloat = Field(1.0, ge=0.0)
    factor_max: CoercedFloat = Field(1.0, ge=0.0)  # must be >= factor_min


class PlaylistTiming(LedFxModel):
    model_config = ConfigDict(extra="allow")

    jitter: Jitter = Jitter()


class Playlist(LedFxModel):
    model_config = ConfigDict(extra="allow")

    # 'id' is optional when creating a playlist via the API. If omitted,
    # the server will auto-generate (slug) an id from the provided "name".
    # if present and the id exists, the playlist will be overwritten
    id: str
    name: str
    items: list[PlaylistItem]
    default_duration_ms: int = Field(500, ge=500)
    mode: Literal["sequence", "shuffle"] = "sequence"
    timing: PlaylistTiming = PlaylistTiming()
    tags: list[object] = []
    image: str | None = "Wallpaper"
```

The runtime `timing` override on `{"action": "start"}` is validated with `PlaylistTiming`.

---

## Implementation Notes

- **Single active playlist** at a time simplifies UX and scheduling; starting a new one implicitly stops any active playlist.
- **Timer scheduling:** the implementation uses an asyncio task to activate scenes and sleep the appropriate duration; durations are computed from `item.duration_ms` or `default_duration_ms` and subject to a minimum.
- **Shuffle behavior:** The runtime supports sequence and simple shuffle modes.
- **Error handling:**
  - Empty `items` → `start` is rejected with an error response.
  - Missing `scene_id` in items → the implementation either skips invalid items or fails validation at upsert time depending on validation rules.
  - Scene activation exceptions are logged and the runner will advance to avoid deadlocks when configured to be resilient.
- **Events (names/payloads):**
  - `playlist_started` — payload: `{ "playlist_id": "<id>", "index": <int> }`
  - `playlist_advanced` — payload: `{ "playlist_id": "<id>", "index": <int> }`
  - `playlist_paused` — payload: `{ "playlist_id": "<id>", "index": <int> }`
  - `playlist_resumed` — payload: `{ "playlist_id": "<id>", "index": <int> }`
  - `playlist_stopped` — payload: `{ "playlist_id": "<id>" }`

## Events

The backend fires simple events to notify about playlist lifecycle changes. These are emitted on the server's internal event bus and are also available to any integrations or UI listeners that subscribe to runtime events.

Each event includes a small JSON payload. Here are the supported events, when they are emitted, and their payload shapes:

- **playlist_started**
  - When: emitted immediately after a playlist is started (via API or programmatic start).
  - Payload:
    ```json
    { "playlist_id": "pls_4h8n2vq6ya", "index": 0, "scene_id": "scn_0b5k7n1tqd", "effective_duration_ms": 30000 }
    ```
  - Notes: `index` is the concrete position within the current play order and `scene_id` is the scene activated at that index (if available).

- **playlist_advanced**
  - When: emitted each time the playlist advances to a new item (auto-advance or after a `next`/`prev`).
  - Payload:
    ```json
    { "playlist_id": "pls_4h8n2vq6ya", "index": 1, "scene_id": "scn_6v0x4c8hsa", "effective_duration_ms": 45000 }
    ```

- **playlist_paused**
  - When: emitted when playback is paused.
  - Payload:
    ```json
    { "playlist_id": "pls_4h8n2vq6ya", "index": 1, "scene_id": "scn_6v0x4c8hsa", "effective_duration_ms": 45000, "remaining_ms": 12000 }
    ```
  - Notes: the runtime will also store `remaining_ms` for the current item so callers can resume from the same point. The `playlist_paused` event includes the `remaining_ms` value.

- **playlist_resumed**
  - When: emitted when playback is resumed after a pause.
  - Payload:
    ```json
    { "playlist_id": "pls_4h8n2vq6ya", "index": 1, "scene_id": "scn_6v0x4c8hsa", "effective_duration_ms": 45000, "remaining_ms": 12000 }
    ```

- **playlist_stopped**
  - When: emitted when a playlist is stopped (either explicitly or because another playlist was started).
  - Payload:
    ```json
    { "playlist_id": "pls_4h8n2vq6ya", "effective_duration_ms": 45000, "remaining_ms": 12000 }
    ```

- **Timing jitter (if enabled):**
  - On each new item start (start/next/prev/auto-advance), sample a factor uniformly in `[factor_min, factor_max]` and apply it to the base duration; clamp to a sane minimum (e.g., 500ms).
  - Resuming from pause uses stored `remaining_ms` and does not re-sample.