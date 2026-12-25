# Sendspin Servers API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

LedFx can take its audio from a Sendspin server, such as Music Assistant, as one of its
players. This page is about the list of servers that LedFx knows, and the search for others.
[Sendspin Audio Streaming](../settings/sendspin.md) is the page for users, and says which
versions of a server work.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/sendspin/servers` | [List the servers](#get-apisendspinservers) |
| POST | `/api/sendspin/servers` | [Add a server](#post-apisendspinservers) |
| PUT | `/api/sendspin/servers/{id}` | [Change a server](#put-apisendspinserversid) |
| DELETE | `/api/sendspin/servers/{id}` | [Remove a server](#delete-apisendspinserversid) |
| GET | `/api/sendspin/discover` | [Search the network for servers](#get-apisendspindiscover) |

Most failures have HTTP 200, so look at `status`: see
[Requests and answers](api.md#requests-and-answers). Changes count at once and are saved.

Sendspin needs Python 3.12 or newer and the package `aiosendspin`. Without them, `sendspin` in
the `features` of `GET /api/info` is `false`, and every request on this page fails with
`Sendspin is not available. Requires Python 3.12+ and aiosendspin package.`

Each server is in the list of audio inputs (`GET /api/audio/devices`) as `SENDSPIN: <id>`.
LedFx connects to it only when it is the chosen input (`PUT /api/audio/devices`). When a server
is added or removed, LedFx sends the websocket event
[`audio_device_list_changed`](websocket.md#sound).

## The server object

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `server_url` | string | required | The server's address. It begins with `ws://` or `wss://`. |
| `client_name` | string | `"LedFx"` | What the server calls this LedFx. |

In a user name or password in `server_url`, write `/` as `%2F`, `?` as `%3F`, `#` as `%23` and `@`
as `%40`.

## GET `/api/sendspin/servers`

Returns the servers by id. The answer has no `status`.

```json
{
  "servers": {
    "living-room": {
      "server_url": "ws://192.0.2.12:8927/sendspin",
      "client_name": "LedFx"
    }
  }
}
```

## POST `/api/sendspin/servers`

Adds a server. The body has the fields above and an `id`. LedFx makes the `id` lowercase, with
hyphens between its words: "Living Room" becomes `living-room`. One that a server has already
is refused.

```bash
curl -X POST http://localhost:8888/api/sendspin/servers \
  -H "Content-Type: application/json" \
  -d '{"id": "living-room", "server_url": "ws://192.0.2.12:8927/sendspin"}'
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Sendspin server 'living-room' added."
  }
}
```

## PUT `/api/sendspin/servers/{id}`

Changes the fields in the body, and leaves the others as they are. If LedFx listens to this
server, it connects again with the new settings.

```bash
curl -X PUT http://localhost:8888/api/sendspin/servers/living-room \
  -H "Content-Type: application/json" \
  -d '{"server_url": "ws://192.0.2.20:8927/sendspin"}'
```

## DELETE `/api/sendspin/servers/{id}`

Removes a server. If LedFx listens to it, the stream stops. LedFx then changes to no other
input by itself.

```bash
curl -X DELETE http://localhost:8888/api/sendspin/servers/living-room
```

## GET `/api/sendspin/discover`

Searches the local network for servers by mDNS, and answers when the time is over. It adds
none of them.

The query parameter `timeout` says how many seconds to search, from `0.1` to `30.0`. The default
is `3.0`.

```bash
curl "http://localhost:8888/api/sendspin/discover?timeout=5"
```

```json
{
  "status": "success",
  "payload": {
    "type": "info",
    "reason": "Discovery complete. 1 server(s) found."
  },
  "data": {
    "servers": [
      {
        "name": "Living Room",
        "server_url": "ws://192.0.2.12:8927/sendspin",
        "host": "192.0.2.12",
        "port": 8927,
        "already_configured": false
      }
    ]
  }
}
```

| Field | Description |
|-------|-------------|
| `name` | What the server calls itself. If it doesn't tell a name that can be shown, this is its mDNS name, which can be a key such as `Eg-HpzjKb8In1EqfW_x`. |
| `server_url` | Its address, for `POST /api/sendspin/servers`. |
| `host` | Its IP address, or its hostname if it gave no address. |
| `port` | Its port. |
| `already_configured` | Whether a server in LedFx's list has exactly this `server_url`. |

When it finds none, `servers` is empty and the request is still a success. When LedFx can't
search the network, the answer has HTTP 202 and `"status": "failed"`.

## Staying connected

The setting `sendspin_always_on` (`PUT /api/config`) is `true` by default: LedFx stays connected
to the chosen server while no effect needs sound. With `false` it connects when one does.

When LedFx can't use the chosen server, it sends the websocket event
[`audio_source_error`](websocket.md#sound).
