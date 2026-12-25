# Snapcast Servers API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

LedFx can take its audio from a [Snapcast](https://github.com/snapcast/snapcast) server, as one of
its clients. This page is about the list of servers that LedFx knows.
[Snapcast Audio Streaming](../settings/snapcast.md) is the page for users.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/snapcast/servers` | [List the servers](#get-apisnapcastservers) |
| POST | `/api/snapcast/servers` | [Add a server](#post-apisnapcastservers) |
| PUT | `/api/snapcast/servers/{id}` | [Change a server](#put-apisnapcastserversid) |
| DELETE | `/api/snapcast/servers/{id}` | [Remove a server](#delete-apisnapcastserversid) |

Most failures have HTTP 200, so look at `status`: see
[Requests and answers](api.md#requests-and-answers). Changes count at once and are saved.

Each server is in the list of audio inputs (`GET /api/audio/devices`) as `SNAPCAST: <id>`.
LedFx connects to it only when it is the chosen input (`PUT /api/audio/devices`). When a server
is added or removed, LedFx sends the websocket event
[`audio_device_list_changed`](websocket.md#sound).

`snapcast_flac` in the `features` of `GET /api/info` says whether LedFx can play `flac`
streams. They need the library libsndfile.

## The server object

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `host` | string | required | The server's hostname or IP address, not a URL and without the port. An IPv6 address can be in brackets. |
| `port` | integer | `1704` | The server's stream port, from 1 to 65535. |
| `client_name` | string | `"LedFx"` | What the server calls this LedFx. |

## GET `/api/snapcast/servers`

Returns the servers by id. The answer has no `status`.

```json
{
  "servers": {
    "living-room": {
      "host": "192.0.2.20",
      "port": 1704,
      "client_name": "LedFx"
    }
  }
}
```

## POST `/api/snapcast/servers`

Adds a server. The body has the fields above and an `id`. LedFx makes the `id` lowercase, with
hyphens between its words: "Living Room" becomes `living-room`. One that a server has already
is refused.

```bash
curl -X POST http://localhost:8888/api/snapcast/servers \
  -H "Content-Type: application/json" \
  -d '{"id": "living-room", "host": "192.0.2.20", "client_name": "Living Room LEDs"}'
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Snapcast server 'living-room' added."
  }
}
```

When LedFx can't play `flac`, the server is added too, but `payload.type` is `warning`.

## PUT `/api/snapcast/servers/{id}`

Changes the fields in the body, and leaves the others as they are. If LedFx listens to this
server, it connects again with the new settings.

```bash
curl -X PUT http://localhost:8888/api/snapcast/servers/living-room \
  -H "Content-Type: application/json" \
  -d '{"port": 1705}'
```

## DELETE `/api/snapcast/servers/{id}`

Removes a server. If LedFx listens to it, the stream stops. LedFx then changes to no other
input by itself.

```bash
curl -X DELETE http://localhost:8888/api/snapcast/servers/living-room
```

## Staying connected

The setting `snapcast_always_on` (`PUT /api/config`) is `true` by default: LedFx stays connected
to the chosen server while no effect needs sound. With `false` it connects when one does.

## Audio Source Errors

LedFx sends the websocket event [`audio_source_error`](websocket.md#sound) when it can't use the chosen server. It
has `error_type`, a `message` for people, and `device_name`, such as `SNAPCAST: living-room`.

| `error_type` | Meaning |
|--------------|---------|
| `snapcast_device_not_found` | The chosen server is not in the list any more. |
| `snapcast_device_unavailable` | LedFx could not open its stream. |
| `snapcast_codec_unsupported` | LedFx can't play the stream's codec or its sample size: see [Supported codecs](../settings/snapcast.md#supported-codecs). |
| `snapcast_codec_unavailable` | The stream is `flac`, and LedFx can't find libsndfile. |
| `snapcast_codec_invalid` | LedFx could not read the start of the stream. |
