# WebSocket API

In addition to the REST APIs LedFx has a WebSocket API for streaming
realtime data. The primary use for this is for things like effect
visualizations in the frontend.

Will document this further once it is more well defined. The general
structure will be event registration based.

::: warning
The documentation on websockets need a LOT of legacy implementation.
New sections are added as new events are commited, but all the pre-existing behaviour is currently not documented
:::

## Event subscriptions

Every client message is a JSON object with an integer `id` and a `type`.
Replies and event deliveries carry the same `id`, so a client correlates
them with its own request.

### subscribe_event

``` json
{"id": 9004, "type": "subscribe_event", "event_type": "effect_set", "event_filter": {"virtual_id": "vrt_7k2m9x4qwe"}}
```

- `event_type`: required, a nonempty string naming the event.
- `event_filter`: optional object. An event is delivered only when every
  key matches the same field of the event. Omit it, or send `{}` or `null`,
  for every event of that type.
- `ack`: optional boolean, default `false`. See
  [Subscription acknowledgements](#subscription-acknowledgements).
- `binary`: optional boolean, default `false`; only for
  `visualisation_update`. Send the pixels as [binary frames](#binary-frames).

The `id` names the subscription. Subscribing again with the same `id`
replaces the earlier subscription, including its filter, and discards any
of its deliveries that were still queued.

Each matching event arrives as:

``` json
{"id": 9004, "type": "event", "event_type": "effect_set", "...": "event fields"}
```

### unsubscribe_event

``` json
{"id": 9004, "type": "unsubscribe_event"}
```

Removes the subscription and discards its queued deliveries. An unknown
`id` is ignored.

### Error replies

A rejected request gets a reply with `success: false`:

``` json
{"id": 9004, "success": false, "error": {"message": "event_type must be a nonempty string"}}
```

`subscribe_event` is rejected when `event_type` is missing or not a
string, `event_filter` is neither an object nor `null`, `ack` or `binary` is
not a boolean, the subscription cannot be binary, or the
event cannot be subscribed to (the message names what to use instead).
An unknown `type` gets `Unknown command type.`.

A JSON object without an integer `id` and a `type` gets
`Invalid message format.` when it carried an `id`, and the server closes
the connection after giving that reply up to a second to be sent. Text
that is not JSON closes the connection without a reply.

### Subscription acknowledgements

By default a subscription is silent: nothing confirms it was installed.
A client that fetches current state over REST and then relies on events
for changes can miss an event fired in between. Acknowledgements close
that gap: subscribe with `ack: true`, wait for the result, then fetch.

Check that the server supports them first. Servers without this feature
answer `get_event_capabilities` with `Unknown command type.`.

``` json
{"id": 1, "type": "get_event_capabilities"}
```

``` json
{"id": 1, "type": "result", "success": true, "result": {"subscription_ack": 1}}
```

`subscription_ack` is the version of the acknowledgement protocol. Then:

``` json
{"id": 9004, "type": "subscribe_event", "event_type": "effect_set", "ack": true}
```

``` json
{"id": 9004, "type": "result", "success": true, "result": {"subscription_id": 9004, "event_type": "effect_set", "installed": true}}
```

Once the result arrives, the listener is installed: every later matching
event is eligible for delivery on that subscription while it stays
active. Replacing or unsubscribing it discards deliveries still queued.

### Backlog and close code 1013

Messages to a client wait in a bounded queue of 256. Visualisation and
device frames do not count against it: only the newest frame for each
target is kept.

The server closes the connection with code **1013**
(`control backlog; reconnect and resync`) when:

- a `result` reply has to be queued and the queue is full, whatever it
  holds; or
- an ordinary message arrives at a full queue that already holds a
  `result` reply or final error reply.

When an ordinary message arrives at a full queue holding neither, the
server drops the queued messages, as it always has, and carries on. An
acknowledgement is therefore either delivered or the connection closes;
it is never silently lost.

On a 1013 close, reconnect, subscribe again, and fetch current state
again over REST.

### Close code 1012 when LedFx stops

When LedFx stops, for a restart or a shutdown, it closes every connection
with code **1012** (service restart). Wait a few seconds, then reconnect a
limited number of times: while LedFx stops, it refuses new websockets with
HTTP status 503, and after a shutdown nothing answers. After
reconnecting, subscribe again and fetch current state again over REST; the
`client_id` is a new one. LedFx waits one second for a client to answer the
close, then drops the connection.


## Websocket client UIDs

This functionality is intended to support notification between clients of connect / disconnect and sync actions

```mermaid
sequenceDiagram
    participant Client
    participant ClientEndpoint as ClientEndpoint (/api/clients)
    participant WebSocketMgr as WebsocketConnection
    participant EventSystem as Event System

    Note over Client,EventSystem: WebSocket Connection Flow
    Client->>WebSocketMgr: Establish WebSocket connection
    WebSocketMgr->>WebSocketMgr: Extract client IP from request.remote
    WebSocketMgr->>WebSocketMgr: Generate UUID for client
    WebSocketMgr->>WebSocketMgr: Store UUID to IP mapping (loop only, no lock needed)
    WebSocketMgr-->>Client: Send JSON {event_type: client_id, client_id: UUID}
    WebSocketMgr->>EventSystem: Fire ClientConnectedEvent(UUID, IP)

    Note over Client,EventSystem: Client List Retrieval
    Client->>ClientEndpoint: GET /api/clients
    ClientEndpoint->>WebSocketMgr: get_all_clients_metadata()
    WebSocketMgr->>WebSocketMgr: Return copy of client metadata
    WebSocketMgr-->>ClientEndpoint: UUID to IP mapping dictionary
    ClientEndpoint-->>Client: HTTP 200 with result client_list

    Note over Client,EventSystem: WebSocket Disconnection Flow
    Client->>WebSocketMgr: Close WebSocket connection
    WebSocketMgr->>WebSocketMgr: Remove UUID from ip_uid_map (loop only, no lock needed)
    WebSocketMgr->>EventSystem: Fire ClientDisconnectedEvent(UUID, IP)
```

On opening a websocket connection the client will be assigned a UID stored along with the client IP address. noting that mulitple client can exist on one IP address. Multiple browser tabs for example.

The assigned UID will be returned to the client via an event on the websocket of the following structure

``` json
{
  "event_type": "client_id",
  "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c"
}
```

A client can store its own id to enable filtering out of events generated by itself.

### Client Events

The following events are available for a client to subscribe to via its websocket

#### client_connected

Generated when a new client is connected to the backend by its own websocket

``` json
{
  "event_type": "client_connected",
  "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c",
  "client_ip": "1.2.3.4"
}
```

#### client_disconnected

Generated when an existing client disconnects its websocket to the backend.

``` json
{
  "event_type": "client_disconnected",
  "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c",
  "client_ip": "1.2.3.4"
}
```

#### client_broadcast

Generated when a client broadcasts a message to other clients. See [Client Management (Client Metadata & Broadcasting)](#client-management-client-metadata--broadcasting) below for details on the new client broadcasting system.

> **Note**: The legacy `client_sync` event has been replaced by the more secure and flexible `client_broadcast` event. See [Client Sync Migration Guide](../developer/dev_notes/client_sync_migration_guide.md) for migration instructions.

### client rest api

The following rest api calls support client tracking

#### /api/clients

**GET**

::: warning BREAKING CHANGE
As of this version, GET /api/clients returns full client metadata objects instead of simple IP strings.
:::

Returns metadata for all active websocket clients

``` json
{
  "823f78cd-24fa-4cd4-908f-979249350dea": {
    "ip": "127.0.0.1",
    "name": "Living Room Display",
    "type": "visualiser",
    "device_id": "dev_0c3r8t5hzn",
    "connected_at": 1708272000.123
  },
  "34361601-1416-428d-9b89-37c82281222d": {
    "ip": "127.0.0.1",
    "name": "Controller App",
    "type": "controller",
    "device_id": null,
    "connected_at": 1708272010.789
  },
  "8743a845-40ba-4427-8ae6-361b2be6fac6": {
    "ip": "1.2.3.4",
    "name": "Client-8743a845",
    "type": "unknown",
    "device_id": null,
    "connected_at": 1708272020.456
  }
}
```

**Metadata Fields:**
- `ip`: Client IP address
- `name`: Client-provided name (or auto-generated `Client-{uuid[:8]}`)
- `type`: Client type - one of: `controller`, `visualiser`, `mobile`, `display`, `api`, `unknown`
- `device_id`: Optional device identifier provided by client
- `connected_at`: Unix timestamp when client connected

> **📘 For Client Management**: Client metadata management, broadcasting, and related functionality has been moved to its own comprehensive documentation. See:
> - [WebSocket Client API](websocket_client.md) - Full API specification
> - [WebSocket Client Examples](../developer/websocket_client_examples.md) - Practical implementation examples
> - [Client Sync Migration Guide](../developer/dev_notes/client_sync_migration_guide.md) - Migration from legacy sync system

## Client Management (Client Metadata & Broadcasting)

> **📘 Quick Start**: See [WebSocket Client Examples Guide](../developer/websocket_client_examples.md) for practical implementation examples.
>
> **🔄 Migrating from Legacy?** If your code uses the old `POST /api/clients` sync action, see [Client Sync Migration Guide](../developer/dev_notes/client_sync_migration_guide.md).

LedFx provides a client management system that allows WebSocket clients to:
- Set persistent metadata (name, type, device ID)
- Update their display name
- Broadcast messages to other connected clients
- Receive notifications when client list changes

### Client Metadata

Clients can provide metadata about themselves to enable better identification and targeted communication.

#### set_client_info WebSocket Message

Set client metadata when first connecting. This is typically sent once after receiving the `client_id` event.

**Client → Server:**
``` json
{
  "id": 1,
  "type": "set_client_info",
  "data": {
    "name": "Living Room Display",
    "type": "visualiser",
    "device_id": "dev_0c3r8t5hzn"
  }
}
```

**Fields:**
- `name` (optional): Display name for this client. If not provided or conflicts with existing name, will auto-generate or append counter
- `type` (optional): Client type - one of: `controller`, `visualiser`, `mobile`, `display`, `api`, `unknown`. Defaults to `unknown`.
- `device_id` (optional): Optional device identifier string

**Server → Client Response:**
``` json
{
  "id": 1,
  "event_type": "client_info_updated",
  "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c",
  "name": "Living Room Display",
  "type": "visualiser",
  "name_conflict": false
}
```

**Response Fields:**
- `client_id`: UUID of this client
- `name`: Final assigned name (may differ from requested if conflict occurred)
- `type`: Final assigned type
- `name_conflict`: `true` if name was modified due to conflict, `false` otherwise

**Name Conflict Handling:**
If the requested name is already taken, the server will append a counter:
- First conflict: `"Display"` → `"Display (2)"`
- Second conflict: `"Display (2)"` → `"Display (3)"`
- And so on...

#### update_client_info WebSocket Message

Update client name and/or type while connected.

**Client → Server:**
``` json
{
  "id": 2,
  "type": "update_client_info",
  "data": {
    "name": "Bedroom Display",
    "type": "visualiser"
  }
}
```

**Fields:**
- `name` (optional): New display name for this client. Must be unique across connected clients.
- `type` (optional): New client type - one of: `controller`, `visualiser`, `mobile`, `display`, `api`, `unknown`. Invalid types default to `unknown`.

**Server → Client Success:**
``` json
{
  "id": 2,
  "event_type": "client_info_updated",
  "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c",
  "name": "Bedroom Display",
  "type": "visualiser"
}
```

**Server → Client Error (Name Taken):**
``` json
{
  "id": 2,
  "success": false,
  "error": {
    "message": "Name 'Bedroom Display' is already taken by another client"
  }
}
```

#### clients_updated Event

Generated when client list or metadata changes (connect, disconnect, name update).

``` json
{
  "event_type": "clients_updated"
}
```

**Usage:**
Subscribe to this event to be notified when to refetch the client list via `GET /api/clients`.

### Client-to-Client Broadcasting

Clients can broadcast messages to other connected clients through the server. The server ensures sender identity is authenticated and cannot be spoofed.

#### broadcast WebSocket Message

Broadcast a message to other clients based on target specification.

**Client → Server:**
``` json
{
  "id": 3,
  "type": "broadcast",
  "data": {
    "broadcast_type": "scene_sync",
    "target": {
      "mode": "type",
      "value": "visualiser"
    },
    "payload": {
      "scene_id": "scn_5h2k9w7qxc",
      "action": "activate"
    }
  }
}
```

**Required Fields:**
- `broadcast_type`: Type of broadcast - one of: `visualiser_control`, `scene_sync`, `color_palette`, `custom`
- `target`: Object specifying recipients (see Target Modes below)
- `payload`: Dictionary with custom data (max 2048 bytes when JSON-encoded)

**Target Modes:**

1. **Broadcast to All:**
``` json
{
  "mode": "all"
}
```

2. **Broadcast to Client Type:**
``` json
{
  "mode": "type",
  "value": "visualiser"
}
```

3. **Broadcast to Specific Names:**
``` json
{
  "mode": "names",
  "names": ["Living Room Display", "Bedroom Display"]
}
```

4. **Broadcast to Specific UUIDs:**
``` json
{
  "mode": "uuids",
  "uuids": ["823f78cd-24fa-4cd4-908f-979249350dea", "34361601-1416-428d-9b89-37c82281222d"]
}
```

**Server → Client Success:**
``` json
{
  "id": 3,
  "event_type": "broadcast_sent",
  "broadcast_id": "b-e7a3f2d1-4cd4-45e1-9b89-37c82281222d",
  "targets_matched": 2,
  "target_uuids": [
    "823f78cd-24fa-4cd4-908f-979249350dea",
    "34361601-1416-428d-9b89-37c82281222d"
  ]
}
```

**Server → Client Error (No Targets):**
``` json
{
  "id": 3,
  "success": false,
  "error": {
    "message": "No clients matched target specification: {\"mode\": \"type\", \"value\": \"nonexistent\"}"
  }
}
```

**Server → Client Error (Payload Too Large):**
``` json
{
  "id": 3,
  "success": false,
  "error": {
    "message": "Payload size (2500 bytes) exceeds maximum (2048 bytes)"
  }
}
```

#### client_broadcast Event

Generated when a client broadcasts a message.

**Important - Client-Side Filtering Required:**
This event is sent to **ALL clients subscribed** to `client_broadcast`, regardless of the broadcast target specification. Clients **MUST** check if their UUID is in the `target_uuids` array before processing the broadcast. This is a client-side filtering pattern - the server does not selectively send to specific WebSocket connections.

``` json
{
  "event_type": "client_broadcast",
  "broadcast_id": "b-e7a3f2d1-4cd4-45e1-9b89-37c82281222d",
  "broadcast_type": "scene_sync",
  "sender_uuid": "8743a845-40ba-4427-8ae6-361b2be6fac6",
  "sender_name": "Controller App",
  "sender_type": "controller",
  "target_uuids": [
    "823f78cd-24fa-4cd4-908f-979249350dea",
    "34361601-1416-428d-9b89-37c82281222d"
  ],
  "payload": {
    "scene_id": "scn_5h2k9w7qxc",
    "action": "activate"
  }
}
```

**Event Fields:**
- `broadcast_id`: Server-generated unique ID for this broadcast
- `broadcast_type`: Type of broadcast
- `sender_uuid`: UUID of the client that sent the broadcast (server-authenticated)
- `sender_name`: Display name of sender (server-derived)
- `sender_type`: Type of sender client (server-derived)
- `target_uuids`: List of UUIDs that matched the target specification (clients MUST check if their UUID is in this list)
- `payload`: Custom data from sender

**Critical:** `target_uuids` is a filter list, not a delivery restriction. All subscribers receive this event.

**Important Security Note:**
All sender identity fields (`sender_uuid`, `sender_name`, `sender_type`) are derived by the server from the authenticated WebSocket connection and cannot be spoofed by the client.

**Usage Example:**
``` javascript
// Subscribe to broadcasts
websocket.send(JSON.stringify({
  id: 1,
  type: "subscribe_event",
  event_type: "client_broadcast"
}));

// Handle incoming broadcasts
websocket.onmessage = (event) => {
  const data = JSON.parse(event.data);

  if (data.event_type === "client_broadcast") {
    // REQUIRED: Check if this broadcast is intended for us
    // All subscribers receive this event - we must filter client-side
    if (!data.target_uuids.includes(myClientId)) {
      return; // Not for us - ignore
    }

    // Optional: Filter out our own broadcasts
    if (data.sender_uuid === myClientId) {
      return; // We sent this - ignore
    }

    // Now process the broadcast
    handleBroadcast(data.broadcast_type, data.payload);
  }
};
```

### Example Client Flow

1. **Connect and Register:**
``` javascript
// Receive client ID
{"event_type": "client_id", "client_id": "uuid..."}

// Set metadata
{"id": 1, "type": "set_client_info", "data": {"name": "My App", "type": "controller"}}

// Receive confirmation
{"id": 1, "event_type": "client_info_updated", ...}
```

2. **Subscribe to Events:**
``` javascript
// Subscribe to client list changes
{"id": 2, "type": "subscribe_event", "event_type": "clients_updated"}

// Subscribe to broadcasts
{"id": 3, "type": "subscribe_event", "event_type": "client_broadcast"}
```

3. **Send Broadcast:**
``` javascript
// Broadcast to all visualisers
{
  "id": 4,
  "type": "broadcast",
  "data": {
    "broadcast_type": "color_palette",
    "target": {"mode": "type", "value": "visualiser"},
    "payload": {"colors": ["#ff0000", "#00ff00", "#0000ff"]}
  }
}
```

## System Events

System events are loosely related events emitted when changes are made that effect the system as a whole. e.g. global pause, system configuration changes, audio input device changes, etc.

### global_pause
The `global_pause` event is emitted when the global paused state is changed. This state can be changed via the Web UI, the REST API, or via a command line argument.

**Payload Example:**
```json
{
  "event_type": "global_pause",
  "paused": true
}
```

**Fields:**
- `event_type`: Always `"global_pause"`.
- `paused`: Current paused state.

### base_config_update
The `base_config_update` event is emitted when the system configuration is updated.

**Payload Example:**
```json
{
  "event_type": "base_config_update",
  "config": {
    // TODO
  }
}
```

**Fields:**
- `event_type`: Always `"base_config_update"`.
- `config`: The updated system configuration.

### audio_input_device_changed
The `audio_input_device_changed` event is emitted when the an audio reactive effect is enabled and the configured audio device is changed.

**Payload Example:**
```json
{
  "event_type": "audio_input_device_changed",
  "audio_input_device_name": "ALSA: default"
}
```

**Fields:**
- `event_type`: Always `"audio_input_device_changed"`.
- `audio_input_device_name`: The friendly name of the selected audio device.

### audio_device_list_changed
The `audio_device_list_changed` event is emitted when the system audio device list changes (devices are added or removed). LedFx uses the `audio-hotplug` library to automatically detect device changes and refresh the internal audio device list.

**Payload Example:**
```json
{
  "event_type": "audio_device_list_changed"
}
```

**Fields:**
- `event_type`: Always `"audio_device_list_changed"`.

**Usage:**
When this event is received, the frontend should re-fetch the device list via `/api/audio/devices` to update the UI. The backend has already refreshed its internal device cache, so the API will return the current device list.

### colors_updated
The `colors_updated` event is emitted when user-defined colors or gradients are added, modified, or deleted, over any API.

**Payload Example:**
```json
{
  "event_type": "colors_updated"
}
```

**Fields:**
- `event_type`: Always `"colors_updated"`.

**Usage:**
Subscribe to this event to be notified when the colors or gradients collection changes so the frontend can refetch the updated list via `GET /api/colors`. This ensures the UI color pickers and gradient selectors stay synchronized with the backend.

## Virtuals Events

Virtuals events allow a client to be notified of changes to a virtual's active state or configuration.

### virtual_pause
The `virtual_pause` event is emitted when the active state of a virtual changes.

**Payload Example:**
```json
{
  "event_type": "virtual_pause",
  "virtual_id": "my_virtual_id",
  "paused": true
}
```

**Fields:**
- `event_type`: Always `"virtual_pause"`.
- `virtual_id`: Identifier of the virtual entity.
- `paused`: Current paused state of virtual entity.

### visualisation_update
The `visualisation_update` event carries the pixels of a virtual or device. It
is sent at most `visualisation_fps` times a second per virtual or device, and
is downsampled to at most `visualisation_maxlen` pixels.

The internal `virtual_update` and `device_update` events fire on every frame
for in-process listeners only, and cannot be subscribed to over the
websocket; subscribing to them returns an error. Use `visualisation_update` instead, filtered to one virtual with
`"event_filter": {"vis_id": "my_virtual_id"}`. `resource_changed` is refused
too: it is for the websocket of API v2.

**Payload Example:**
```json
{
  "event_type": "visualisation_update",
  "is_device": false,
  "vis_id": "my_virtual_id",
  "pixels": "AAAA/wAA...",
  "shape": [1, 81]
}
```

**Fields:**
- `event_type`: Always `"visualisation_update"`.
- `is_device`: `true` for a device, `false` for a virtual.
- `vis_id`: Identifier of the virtual or device.
- `pixels`: The pixels, encoded by the `transmission_mode` setting. With
  `compressed` (the default), a base64 string of `uint8` RGB bytes, one pixel
  after another. With `uncompressed`, three lists of `uint8` values: red,
  green and blue. A subscription can ask for [binary frames](#binary-frames)
  instead.
- `shape`: `[rows, columns]` of the pixels.

#### Binary frames

A client that draws many pixels can ask for them as binary websocket messages,
which are a quarter smaller than `compressed` and need no decoding:

``` json
{"id": 7, "type": "subscribe_event", "event_type": "visualisation_update", "event_filter": {"vis_id": "my_virtual_id"}, "binary": true}
```

This is up to each subscription, whatever `transmission_mode` says. On one
connection, subscribe to a light either way and not both: LedFx keeps only the
newest frame of a light for a connection, so only one of the two gets it.

A frame does not name its `vis_id`: the subscription's id says whose pixels it
holds. So the `event_filter` has to name one `vis_id`, and the `id` has to be from
0 to 4294967295. Without these the subscription is refused.

The message is a header of 12 bytes, little-endian, and then the pixels, row by
row, a byte each for red, green and blue:

| Bytes | Field |
| --- | --- |
| 0 | `0x4C` |
| 1 | the version, `1` |
| 2 | flags; bit 0 is set for a device |
| 3 | bytes per pixel, `3` |
| 4-7 | the subscription's `id` |
| 8-9 | rows |
| 10-11 | columns |

The client has to read the JSON form too. It gets that for a frame that the header
cannot describe (more than 65535 rows or columns, or fewer pixels than rows), and from a LedFx that does not
know `binary`, which ignores it.

### virtual_config_update
The `virtual_config_update` event is emitted when a virtual's configuration is updated.

**Payload Example:**
```json
{
  "event_type": "virtual_config_update",
  "virtual_id": "my_virtual_id",
  "config" : {
    // TODO
  }
}
```

**Fields:**
- `event_type`: Always `"virtual_config_update"`.
- `virtual_id`: Identifier of the virtual entity.
- `config`: Configuration of the virtual entity.

### virtual_removed
The `virtual_removed` event is emitted after a virtual is removed and the
change is saved: once for each virtual, including each virtual removed with its
device. Scenes then drop the virtual from their entries, so a client showing
scenes can refetch them.

**Payload Example:**
```json
{
  "event_type": "virtual_removed",
  "virtual_id": "my_virtual_id"
}
```

**Fields:**
- `event_type`: Always `"virtual_removed"`.
- `virtual_id`: Identifier of the removed virtual.

### device_geometry_changed
The `device_geometry_changed` event is emitted after a device is added or its
config changes, and when a matrix device (LIFX, Twinkly Squares) measures its
rows.
The virtuals on the device are then fitted to it. The device's own virtual
takes the measured rows, and still spans the whole device if it did before. If
a user laid it out otherwise, it keeps the segments that fit. Other virtuals'
segments are clamped to the device's pixels. A client showing virtuals can
refetch them.

**Payload Example:**
```json
{
  "event_type": "device_geometry_changed",
  "device_id": "my_device_id",
  "rows": 8
}
```

**Fields:**
- `event_type`: Always `"device_geometry_changed"`.
- `device_id`: Identifier of the device.
- `rows`: The rows the device measured, or `null` when it measures none.
  The pixel count is the device's `pixel_count` (`GET /api/devices/{id}`).

## Effect Events

Effect events allow a client to be notified of changes to the active effect and it's configuration.

### effect_set
The `effect_set` event is emitted when a new effect is set on a virtual. This event may be emitted when changing certain effect configurations when the update triggers a transition.

**Payload Example:**
```json
{
  "event_type": "effect_set",
  "effect_name": "Energy 2",
  "effect_id": "energy2-1",
  "virtual_id": "my_virtual_id",
  "effect_type": "energy2",
  "active": true,
  "streaming": false
}
```

**Fields:**
- `event_type`: Always `"effect_set"`.
- `effect_name`: Friendly name of the effect.
- `effect_id`: Identifier of the effect instance (includes instance suffix if multiple instances exist).
- `virtual_id`: Identifier of the virtual entity.
- `effect_type`: Type of the effect without the instance suffix.
- `active`: Whether the virtual is currently active/playing.
- `streaming`: Whether the virtual is currently streaming.

### effect_updated
The `effect_updated` event is emitted when a virtual's active effect's configuration changes.

**Payload Example:**
```json
{
  "event_type": "effect_updated",
  "effect_id": "effect_id",
  "virtual_id": "my_virtual_id"
}
```

**Fields:**
- `event_type`: Always `"effect_updated"`.
- `effect_id`: Identifier of the effect.
- `virtual_id`: Identifier of the virtual entity.

### effect_cleared
The `effect_cleared` event is emitted when an effect is removed from a virtual.

**Payload Example:**
```json
{
  "event_type": "effect_cleared",
  "virtual_id": "my_virtual_id"
}
```

**Fields:**
- `event_type`: Always `"effect_cleared"`.
- `virtual_id`: Identifier of the virtual entity.

### effect_cycle_complete
The `effect_cycle_complete` event is emitted when an effect has shown what it shows once through. Only Text (`texter2d`) emits it, each time its text has scrolled past in side scroll mode. A temporary effect (`fallback`) that emits it ends early.

**Payload Example:**
```json
{
  "event_type": "effect_cycle_complete",
  "virtual_id": "my_virtual_id",
  "effect_id": "texter2d",
  "effect_instance": 42
}
```

**Fields:**
- `event_type`: Always `"effect_cycle_complete"`.
- `virtual_id`: Identifier of the virtual entity.
- `effect_id`: Identifier of the effect instance that finished its cycle.
- `effect_instance`: A number for that effect instance, never reused while LedFx runs. A later effect can reuse `effect_id` once this one has gone; this number tells them apart.

## Diagnostic Events

Diagnostic events are intended to allow improved visibility of performance and development diagnostic via live front end rather than log analysis.

virtual_diag is generated by any virtual running an effect that support advanced / diag and is set to true. At time of writing that is only and all 2d matrix effects. Once established and tested it will be added to all 1d effects as well.

The example given in the following sequence diagram for general_diag is a trivial use case added to noise2d. It will be removed in due course when a better more relevant example is available.

```mermaid
sequenceDiagram
    participant V as Virtual Device
    participant E as Effect (with LogSec)
    participant E2 as Effect (noise2d)
    participant LS as LogSec Monitor
    participant ES as Events System
    participant WS as WebSocket Connection
    participant FE as Frontend Client

    Note over V,FE: Virtual Diag Event Flow

    V->>+E: Execute effect in thread
    E->>+LS: log_sec() - Start frame timing
    LS->>LS: Track FPS, render times

    loop Every Frame
        E->>LS: Render frame
        LS->>LS: Measure render time
        LS->>LS: Update min/max/total times
    end

    LS->>LS: Check if second boundary crossed
    alt Second boundary crossed & diag enabled
        LS->>ES: fire_event(VirtualDiagEvent)
        Note right of LS: Contains virtual_id fps r_avg r_min r_max cycle sleep phy
        ES->>WS: notify_websocket(event)
        WS->>FE: send_event(virtual_diag)
        Note right of FE: Real-time performance metrics
    end

    Note over V,FE: General Diag Event Flow

    V->>+E2: Execute noise2d effect
    alt Test mode enabled
        E2->>E2: draw_test() - Draw diagnostic pattern
        E2->>ES: fire_event(GeneralDiagEvent)
        Note right of E2: Contains debug message for Noise2d width x height
        ES->>WS: notify_websocket(event)
        WS->>FE: send_event(general_diag)
        Note right of FE: Diagnostic message for debugging
    end

    Note over V,FE: WebSocket Subscription Setup

    FE->>WS: subscribe_event("virtual_diag")
    WS->>ES: add_listener(notify_websocket, "virtual_diag")

    FE->>WS: subscribe_event("general_diag")
    WS->>ES: add_listener(notify_websocket, "general_diag")

    Note over V,FE: Event Distribution System

    Note over V,FE: Event Distribution - fire_event calls all registered listeners via loop.call_soon_threadsafe
```

### `virtual_diag`

The `virtual_diag` WebSocket event is emitted when a virtual's diagnostics are updated. It provides real-time performance and timing metrics in units of seconds for a specific virtual entity on a 1 second period

**Payload Example:**
```json
{
  "event_type": "virtual_diag",
  "virtual_id": "my_virtual_id",
  "fps": 48,
  "r_avg": 0.017432,
  "r_min": 0.008123,
  "r_max": 0.022345,
  "cycle": 16.67,
  "sleep": 0.014232,
  "phy":
  {
    "fps": 55,
    "ver": "0.14.4",
    "n": 1024,
    "name": "32x32",
    "rssi": -45,
    "qual": 100
  }
}
```

**Fields:**
- `event_type`: Always `"virtual_diag"`.
- `virtual_id`: Identifier of the virtual entity.
- `fps`: Frames per second being rendered.
- `r_avg`: Average render time.
- `r_min`: Minimum render time.
- `r_max`: Maximum render time.
- `cycle`: Cycle time for the virtual's update loop.
- `sleep`: Sleep time between cycles.
- `phy`: A dictionary containing physical device information:
  - `fps`: Frames per second reported by the physical device.
  - `ver`: Firmware version of the device.
  - `n`: Number of LEDs or pixels in the device.
  - `name`: Name or identifier of the device.
  - `rssi`: Signal strength (RSSI) of the device's connection.
  - `qual`: Connection quality percentage.


**Usage:**
Subscribe to this event to monitor the performance and timing of virtual devices for diagnostics and optimization.

If a virtual is mapped directly to a device and that device is WLED, then an attempt to read the WLED info and extra key details will be made once per second asynchronously via the /json/info api call and returned on phy, unavailable values will be None.

---

### `general_diag`

The `general_diag` WebSocket event is emitted to provide arbitrary diagnostic messages, typically for debugging or informational purposes.

**Payload Example:**
```json
{
  "event_type": "general_diag",
  "debug": "Diagnostic message here",
  "scroll": false
}
```

**Fields:**
- `event_type`: Always `"general_diag"`.
- `debug`: The diagnostic message string.
- `scroll`: Boolean indicating if the message should be scrolled in the UI oe replaced in each cycle.

**Usage:**
Listen for this event to receive general diagnostic messages from the system, which may be useful for debugging or displaying system status in the frontend.
If a monospaced font is used then back end can attempt table live updates with scroll set to false which is default if not explicitly set.
