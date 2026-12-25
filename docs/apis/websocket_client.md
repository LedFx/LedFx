# WebSocket Client API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

On [the websocket](websocket.md), a client can say who it is and send messages to the other
clients, for example to keep two screens on the same scene. How messages, replies and
subscriptions work is on that page. There are
[examples](../developer/websocket_client_examples.md).

:::{note}
LedFx has no login. A client can take any name that is free, and every client can read all
messages. Don't send secrets, and don't trust a message because of its sender's name.
:::

## Say who you are

### set_client_info

``` json
{"id": 1, "type": "set_client_info", "data": {"name": "Living Room Display", "type": "display", "device_id": "tablet-1"}}
```

All of `data` is optional:

- `name`: at most 64 characters; LedFx cuts a longer one. Without it, the name is `Client-` and the
  first 8 characters of the client's id.
- `type`: `controller`, `visualiser`, `mobile`, `display`, `api`, `not-set` or `unknown`. Anything
  else becomes `unknown`, which is also the default.
- `device_id`: an id of your own, by which you know the device again. LedFx only shows it in the
  list of clients.

The reply has the name that the client got:

``` json
{"id": 1, "event_type": "client_info_updated", "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c", "name": "Living Room Display (2)", "type": "display", "name_conflict": true}
```

No two clients have the same name. If another client has it, LedFx adds a number, `(2)` or the next
one that is free, and `name_conflict` is `true`.

LedFx forgets all this when the connection ends. Send it again after each connect.

### update_client_info

Changes the name, the type or both:

``` json
{"id": 2, "type": "update_client_info", "data": {"name": "Bedroom Display", "type": "display"}}
```

The reply is as above, without `name_conflict`. Here LedFx adds no number to a name that another
client has, but refuses it:

``` json
{"id": 2, "success": false, "error": {"message": "Name 'Bedroom Display' is already taken by another client"}}
```

With neither a name nor a type, the error is `No valid updates provided`.

## The list of clients

### GET /api/clients

The clients that said who they are, by their id. Those of API v2 are among them.

``` bash
curl http://localhost:8888/api/clients
```

``` json
{
  "e59d112e-3652-41e5-acb1-94538b4cb27c": {
    "ip": "192.0.2.20",
    "name": "Living Room Display",
    "type": "display",
    "device_id": "tablet-1",
    "connected_at": 1798195147.418
  }
}
```

`connected_at` is a Unix time in seconds. `device_id` is `null` for a client that gave none, and
`name` for one that sent only a `type`, with `update_client_info`.

The event `clients_updated` says that the list may have changed. It comes when a client says who it
is or changes that, and when a connection ends. It doesn't come when one opens: that client isn't in
the list yet.

## Send a message

### broadcast

``` json
{
  "id": 3,
  "type": "broadcast",
  "data": {
    "broadcast_type": "scene_sync",
    "target": {"mode": "type", "value": "display"},
    "payload": {"scene_id": "scn_5h2k9w7qxc"}
  }
}
```

- `broadcast_type`: `visualiser_control`, `scene_sync`, `color_palette` or `custom`. LedFx only
  passes it on, and so it does the `payload`: what they mean is up to the clients.
- `target`: whom it is for, see below.
- `payload`: an object of at most 2048 bytes as JSON. A space after each comma and colon counts,
  also if you send none.

All three are required, and other fields are refused. The sender doesn't have to say who it is
first.

| `target` | Whom it is for |
| --- | --- |
| `{"mode": "all"}` | Every client but the sender |
| `{"mode": "type", "value": "display"}` | The clients of that type |
| `{"mode": "names", "names": ["Wall", "Bedroom Display"]}` | The clients with these names |
| `{"mode": "uuids", "uuids": ["e59d112e-3652-41e5-acb1-94538b4cb27c"]}` | The clients with these ids |

Only clients in [the list](#get-apiclients) can be a target. Names and ids that aren't in it are
left out. The last three can include the sender.

The reply says for whom the message was:

``` json
{"id": 3, "event_type": "broadcast_sent", "broadcast_id": "b-55c7db4a-6e33-4d68-b71e-f6e742d237ca", "targets_matched": 1, "target_uuids": ["e59d112e-3652-41e5-acb1-94538b4cb27c"]}
```

It doesn't say that they got it: a client gets messages only if it subscribed to them.

LedFx sends nothing and answers with an [error](websocket.md#error-replies) when:

- the message is for nobody, also because `value`, `names` or `uuids` is missing or empty:
  `No clients matched target specification: {'mode': 'type', 'value': 'display'}`
- the payload is too large: `Payload size (2109 bytes) exceeds maximum (2048 bytes)`
- a field is missing, wrong or unknown: `Invalid broadcast data: ` and what is wrong with it

### Receive messages

Subscribe to `client_broadcast`:

``` json
{"id": 4, "type": "subscribe_event", "event_type": "client_broadcast"}
```

``` json
{
  "id": 4,
  "type": "event",
  "event_type": "client_broadcast",
  "broadcast_type": "scene_sync",
  "broadcast_id": "b-55c7db4a-6e33-4d68-b71e-f6e742d237ca",
  "sender_uuid": "8743a845-40ba-4427-8ae6-361b2be6fac6",
  "sender_name": "Controller App",
  "sender_type": "controller",
  "target_uuids": ["e59d112e-3652-41e5-acb1-94538b4cb27c"],
  "payload": {"scene_id": "scn_5h2k9w7qxc"}
}
```

:::{warning}
Every client that subscribed gets every message, also the sender, and whoever it is for. Do nothing
with a message unless your own id is in `target_uuids`.
:::

LedFx fills in the three `sender` fields from the connection that the message came on. A sender
that didn't say who it is has the name `Client-` with the first 8 characters of its id, and the type
`unknown`.

Clients of API v2 get these messages too, and theirs come as `client_broadcast`.

## POST /api/clients

Sends the event `client_sync` to all clients that subscribed to it. Its only field is the
`client_id` of the request, which LedFx doesn't check. Without one, it is `unknown`. A
[broadcast](#broadcast) says who really sent it, and can carry data.

``` bash
curl -X POST http://localhost:8888/api/clients \
  -H "Content-Type: application/json" \
  -d '{"action": "sync", "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c"}'
```

``` json
{"status": "success", "action": "sync"}
```

`sync` is the only `action`. Any other, or none, gets HTTP status 200 with an error:

``` json
{"status": "failed", "payload": {"type": "error", "reason": "Required attribute \"action\" was not provided"}}
```
