# Playlists API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

A playlist activates [scenes](scenes.md) one after another, each for a time of its own or
the playlist's. One playlist plays at a time.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/playlists` | [List all playlists](#get-apiplaylists) |
| GET | `/api/playlists/{id}` | [Get one playlist](#get-apiplaylistsid) |
| POST | `/api/playlists` | [Create or replace a playlist](#post-apiplaylists) |
| PUT | `/api/playlists` | [Start, stop and control what plays](#put-apiplaylists) |
| DELETE | `/api/playlists/{id}`, `/api/playlists` | [Delete a playlist](#delete-apiplaylistsid) |

Most failures have HTTP 200, so look at `status`: see
[Requests and answers](api.md#requests-and-answers).

## The playlist object

```json
{
  "id": "pls_4h8n2vq6ya",
  "name": "Evening Cycle",
  "items": [
    { "scene_id": "scn_0b5k7n1tqd", "duration_ms": 30000 },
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
  "image": "Wallpaper"
}
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `id` | string | | LedFx makes it: `pls_` and ten random characters. |
| `name` | string | required | No other playlist can have the same name. Case and spaces around it don't count. |
| `items` | array | required | The scenes, in order. `[]` plays all scenes there are at the start. |
| `items[].scene_id` | string | required | The scene's id. LedFx doesn't check that it exists. When it doesn't, the lights stay as they are for its duration. |
| `items[].duration_ms` | integer | | How long the scene plays, at least 500. Without it, `default_duration_ms` counts. |
| `default_duration_ms` | integer | `500` | At least 500. |
| `mode` | string | `"sequence"` | `"sequence"` plays in order. `"shuffle"` plays every scene once, then all again in a new order. |
| `timing.jitter.enabled` | boolean | `false` | Whether each duration is multiplied by a random factor from `factor_min` to `factor_max`. The result is at least 500 ms. |
| `timing.jitter.factor_min`, `factor_max` | number | `1.0` | 0 or more. `factor_max` can't be less than `factor_min`. |
| `tags` | array | `[]` | For the client. |
| `image` | string or null | `"Wallpaper"` | An icon's name or a picture, for the client: see [`scene_image`](scenes.md#the-scene-object). |

LedFx also stores fields that it doesn't know, and returns them.

## GET `/api/playlists`

Returns all playlists by id. The answer has no `status`.

```json
{
  "playlists": {
    "pls_4h8n2vq6ya": { "id": "pls_4h8n2vq6ya", "name": "Evening Cycle", "items": [] }
  }
}
```

This example and the next one are cut short: each playlist has all fields of
[the playlist object](#the-playlist-object).

## GET `/api/playlists/{id}`

```json
{
  "status": "success",
  "data": {
    "playlist": { "id": "pls_4h8n2vq6ya", "name": "Evening Cycle", "items": [] }
  }
}
```

## POST `/api/playlists`

Without `id`, this creates a playlist. With the `id` of a playlist, it replaces that one as a
whole: a field that you leave out gets its default. An `id` that no playlist has is refused.

```bash
curl -X POST http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Evening Cycle",
    "items": [
      { "scene_id": "scn_0b5k7n1tqd", "duration_ms": 45000 },
      { "scene_id": "scn_9z3e6m2jwr" }
    ],
    "default_duration_ms": 30000
  }'
```

The answer has the stored playlist, with its new `id`, in the same form as
[GET `/api/playlists/{id}`](#get-apiplaylistsid).

A change to the playlist that is playing counts at once:

- The current scene plays on while it is still in the list, wherever it moved. A new duration
  counts from when the scene began. When that is over already, the next scene starts.
- When the current scene is no longer in the list, the next one that still is starts.
- An empty `items` plays every scene from then on.
- In shuffle mode, what has played this round doesn't come again before the next one. New
  scenes are mixed into what is to come.
- A paused playlist stays paused, and the lights stay as they are.
- A `mode` or `timing` given at the start holds until the stop, or until the playlist's own
  `mode` or `timing` changes.

A deleted scene leaves the playing playlist in the same way. A scene made while a playlist
with empty `items` plays joins it at the next start.

## PUT `/api/playlists`

Controls what plays. `action` says how:

| `action` | What it does |
|----------|--------------|
| `start` | Starts the playlist with this `id`, from its beginning. One that plays is stopped first. |
| `stop` | Stops the playlist. The lights stay as they are. |
| `pause` | Keeps the current scene until `resume`. |
| `resume` | Goes on, with the time that the scene had left. |
| `next`, `prev` | Starts the next scene or the one before. A paused playlist stays paused. |
| `state` | Returns what plays. |

Only `start` needs an `id`, and it takes no name in its place. `pause`, `resume`, `next` and
`prev` fail when no playlist plays. `start` fails when `items` is empty and there are no scenes.

`start` can also have `mode` and `timing`. They count in place of the playlist's own until it
stops, and are not stored. `"timing": {}` plays without jitter.

```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{
    "id": "pls_4h8n2vq6ya",
    "action": "start",
    "mode": "shuffle",
    "timing": { "jitter": { "enabled": true, "factor_min": 0.5, "factor_max": 1.5 } }
  }'
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Playlist 'pls_4h8n2vq6ya' started"
  }
}
```

### What plays

```bash
curl -X PUT http://localhost:8888/api/playlists \
  -H "Content-Type: application/json" \
  -d '{"action": "state"}'
```

```json
{
  "status": "success",
  "data": {
    "state": {
      "active_playlist": "pls_4h8n2vq6ya",
      "index": 1,
      "paused": false,
      "order": [0, 2, 1],
      "scenes": ["scn_0b5k7n1tqd", "scn_6v0x4c8hsa", "scn_9z3e6m2jwr"],
      "scene_id": "scn_6v0x4c8hsa",
      "timing": { "jitter": { "enabled": false, "factor_min": 1.0, "factor_max": 1.0 } },
      "mode": "shuffle",
      "effective_duration_ms": 30000,
      "remaining_ms": 12000
    }
  }
}
```

| Field | Description |
|-------|-------------|
| `active_playlist` | The id of the playlist, or `null` when none plays. The answer then has only this, `index` and `paused`. |
| `index` | The place of the current scene in `order` and `scenes`, from 0. |
| `order` | The places in `items`, in the order in which this round plays them. |
| `scenes` | The ids of the scenes, in that order. |
| `scene_id` | The current scene. |
| `mode`, `timing` | What it plays with: from `start`, or else the playlist's own. |
| `effective_duration_ms` | How long the current scene plays in all, after jitter. |
| `remaining_ms` | How much of that is left. |

The last two are missing for the moment until the scene begins.

## DELETE `/api/playlists/{id}`

Deletes a playlist, and stops it first if it plays. If it is the playlist at the start, that
setting is emptied.

```bash
curl -X DELETE http://localhost:8888/api/playlists/pls_4h8n2vq6ya
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Playlist 'pls_4h8n2vq6ya' deleted."
  }
}
```

`DELETE /api/playlists` with the body `{"id": "pls_4h8n2vq6ya"}` does the same.

## Events

A client can [subscribe](websocket.md#event-subscriptions) to these events of the websocket:

| Event | Sent when |
|-------|-----------|
| `playlist_started` | a playlist starts |
| `playlist_advanced` | a scene begins, also the first one, and after `next` and `prev` |
| `playlist_paused` | it is paused |
| `playlist_resumed` | it goes on |
| `playlist_stopped` | it stops, also because another one starts or it is deleted |

```json
{
  "id": 1,
  "type": "event",
  "event_type": "playlist_paused",
  "playlist_id": "pls_4h8n2vq6ya",
  "index": 1,
  "scene_id": "scn_6v0x4c8hsa",
  "effective_duration_ms": 45000,
  "remaining_ms": 12000
}
```

The fields are those of [what plays](#what-plays). `playlist_advanced` has no `remaining_ms`,
and `playlist_stopped` has no `index`. In `playlist_started`, both times are `null`: the
`playlist_advanced` that follows has the duration.

In shuffle mode, each round has a new order. Ask for the `state` again when
`playlist_advanced` comes with an `index` of 0. After `prev` on the first scene, which also
begins a new order, the `index` is that of the last one.
