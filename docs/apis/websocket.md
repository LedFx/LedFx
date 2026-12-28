# WebSocket API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

`GET /api/websocket` opens a websocket. On it, LedFx tells a client what changes, and sends
what the lights show. A client can also send [messages to other clients](websocket_client.md),
sound and pictures. The address is `ws://localhost:8888/api/websocket`, or one with `wss`
[over HTTPS](../howto/https.md). There are [examples](../developer/websocket_client_examples.md)
in Python and JavaScript. LedFx's log has [a websocket of its own](log.md).

A web page can open the websocket only from
[an origin that LedFx accepts](../security.md). The answer to any other is HTTP status 403.

## Messages

LedFx's first message is the id of this connection. Each connection gets a new one:

``` json
{"event_type": "client_id", "client_id": "e59d112e-3652-41e5-acb1-94538b4cb27c"}
```

Every text message of a client is a JSON object with an `id`, which is an integer, and a
`type`:

| `type` | What it does |
| --- | --- |
| `subscribe_event` | [Hear of an event](#subscribe_event) |
| `unsubscribe_event` | [Hear of it no more](#unsubscribe_event) |
| `get_event_capabilities` | [Ask whether subscriptions can be acknowledged](#subscription-acknowledgements) |
| `set_client_info`, `update_client_info` | [Say who you are](websocket_client.md#say-who-you-are) |
| `broadcast` | [Send a message to other clients](websocket_client.md#send-a-message) |
| `audio_stream_start`, `audio_stream_config`, `audio_stream_data`, `audio_stream_data_v2`, `audio_stream_stop` | [Send sound](#send-sound) |
| `song_info` | [Say which song plays](#send-the-song) |

A binary message is [a picture](#send-pictures).

LedFx's replies and events carry the `id` of the message they belong to. A message can be up
to 4 MiB. A larger one ends the connection.

### Error replies

A message that LedFx refuses gets this reply, and the connection stays open:

``` json
{"id": 9004, "success": false, "error": {"message": "Unknown command type."}}
```

These end the connection:

- a JSON object without a `type`, or with an `id` that can't be read as an integer. The reply before
  the end is `Invalid message format.`;
- a JSON object without an `id`, other JSON, and text that is no JSON. They get no reply.

## Event subscriptions

### subscribe_event

``` json
{"id": 9004, "type": "subscribe_event", "event_type": "effect_set", "event_filter": {"virtual_id": "vrt_7k2m9x4qwe"}}
```

- `event_type`: the name of one of the [events](#events). LedFx doesn't check that there is such
  an event.
- `event_filter`: optional. Only events with the same values in these fields are sent.
  Without it, or with `{}` or `null`, all events of that type are.
- `ack`: optional, `false` by default. See
  [Subscription acknowledgements](#subscription-acknowledgements).
- `binary`: optional, `false` by default. Only for `visualisation_update`: send the pixels as
  [binary frames](#binary-frames).

The `id` names the subscription. Subscribing again with the same `id` replaces it, and its events
that still wait are not sent. If LedFx refuses the new one, the old one stays.

Each event has the `id`, the `type` `event`, the `event_type`, and fields of its own:

``` json
{"id": 9004, "type": "event", "event_type": "effect_set", "effect_name": "Rainbow", "effect_id": "rainbow", "virtual_id": "vrt_7k2m9x4qwe", "effect_type": "rainbow", "active": true, "streaming": false}
```

### unsubscribe_event

``` json
{"id": 9004, "type": "unsubscribe_event"}
```

Ends the subscription with this `id`. Its events that still wait are not sent. There is no reply,
also when there is no such subscription.

### Subscription acknowledgements

A subscription gets no reply unless it asks for one. A client that reads the state over REST
and then follows the events can miss a change in between. So subscribe with `"ack": true`, wait
for the result, and then read the state:

``` json
{"id": 9004, "type": "subscribe_event", "event_type": "effect_set", "ack": true}
```

``` json
{"id": 9004, "type": "result", "success": true, "result": {"subscription_id": 9004, "event_type": "effect_set", "installed": true}}
```

An older LedFx ignores `ack`. To find out, send `get_event_capabilities`. The older one answers
`Unknown command type.`, and this one with the version of the acknowledgements:

``` json
{"id": 1, "type": "get_event_capabilities"}
```

``` json
{"id": 1, "type": "result", "success": true, "result": {"subscription_ack": 1}}
```

## When the connection ends

After any end, connect again, subscribe again, and read the state again over REST. The
`client_id` is a new one. LedFx sends no pings, but answers those of a client.

### Close code 1012 when LedFx stops

LedFx closes every connection with code **1012** when it restarts or shuts down. Wait a few
seconds before you connect again. While LedFx stops, it refuses new websockets with HTTP
status 503, and after a shutdown nothing answers.

### Backlog and close code 1013

For a slow client, up to 256 messages wait. Previews don't count: of each light, only the
newest frame waits. When one message more comes:

- If a `result` or a last error reply waits, or the new message is a `result`, LedFx closes the
  connection with code **1013**. So a `result` is never lost while the connection lasts.
- Else LedFx drops all that wait, and goes on with the new one. The client isn't told.

## Events

The tables leave out `id`, `type` and `event_type`, which every event has. An event without fields
only says that something changed: read it again over REST.

### Virtuals and effects

| Event | Sent when | Fields |
| --- | --- | --- |
| `virtual_config_update` | A virtual was made, or its settings changed | `virtual_id`, `config`: all its settings, as in `GET /api/virtuals` |
| `virtual_pause` | A virtual was switched on or off | `virtual_id`, `paused`: `true` when it is off |
| `virtual_removed` | A virtual was removed, also with its device. No scene has it any more | `virtual_id` |
| `global_pause` | All virtuals together were paused, or go on | `paused` |
| `effect_set` | A virtual got an effect, also one of the same type with other settings | See below |
| `effect_updated` | The settings of the running effect changed | `virtual_id`, `effect_id` |
| `effect_cleared` | The effect of a virtual was removed | `virtual_id` |
| `effect_cycle_complete` | The Text effect (`texter2d`) has scrolled its text past once, in side scroll mode. A [fallback effect](api.md#fallback-effects) ends then | `virtual_id`, `effect_id`, `effect_instance` |

The fields of `effect_set`:

- `virtual_id`
- `effect_type`: such as `rainbow`
- `effect_name`: the name for people, such as `Rainbow`
- `effect_id`: the `effect_type`, with a number after it when another effect has that id, such as
  `rainbow-1`. A later effect can get the same id.
- `active`: whether the virtual was on already. If it wasn't, a `virtual_pause` follows when it
  goes on.
- `streaming`: whether another virtual sends to this virtual's device

`effect_instance` is a number that no other effect gets while LedFx runs.

### Devices

| Event | Sent when | Fields |
| --- | --- | --- |
| `device_created` | A device was added | `device_name` |
| `devices_updated` | A device may have come online or gone offline, or a WLED told of another matrix | `device_id` |
| `device_geometry_changed` | A device was added, its settings changed, or it was measured again | `device_id`, `rows`: the rows that LedFx measured, or `null` |

By the time of `device_geometry_changed`, LedFx has fitted the segments of the virtuals to the
device: read the virtuals again.

### Scenes, playlists and songs

- `scene_activated`, `scene_deleted` and `scene_names_changed`: see
  [Scenes](scenes.md#events).
- `playlist_started`, `playlist_advanced`, `playlist_paused`, `playlist_resumed` and
  `playlist_stopped`: see [Playlists](playlists.md#events).
- `now_playing_track_changed`, `now_playing_metadata_changed`, `now_playing_artwork_changed`,
  `now_playing_gradient_changed`, `now_playing_cleared` and `song_detected`: see
  [Now Playing](now_playing.md#events).

### Settings and colors

| Event | Sent when | Fields |
| --- | --- | --- |
| `base_config_update` | `PUT /api/config` or API v2 changed settings, or the silence scene was deleted | `config`: the settings that were sent, and not the others |
| `colors_updated` | A color or gradient of the user was added, changed or deleted | - |

``` json
{"id": 1, "type": "event", "event_type": "base_config_update", "config": {"audio": {"min_volume": 0.3}}}
```

`config` leaves out `melbanks` and `wled_preferences`. When only these were sent, it is `{}`.

### Sound

| Event | Sent when | Fields |
| --- | --- | --- |
| `audio_input_device_changed` | Another sound input was chosen, or LedFx opened another one. It doesn't come before LedFx has listened to sound for the first time since it started | `audio_input_device_name`, such as `WEB AUDIO: Phone` |
| `audio_device_list_changed` | A sound input came or went: read `GET /api/audio/devices` again | - |
| `audio_source_error` | The chosen Sendspin or Snapcast server can't be used | `error_type`, `message`: a sentence for people, `device_name` |
| `silence_scene_entered` | It has been silent for long enough, and LedFx changes the lights as the [silence scene's settings](../developer/silence_scene.md) say | - |
| `silence_scene_exited` | The lights go back to what they did before | - |
| `graph_update` | LedFx analysed a piece of sound, about 60 times a second. Only while an effect needs sound | `graph_id`, `melbank`, `frequencies` |

The `error_type` for Sendspin is `sendspin_device_not_found` (the server isn't in LedFx's list),
`sendspin_device_unavailable` (LedFx can't open it) or `sendspin_server_too_old`. For Snapcast,
see [Audio Source Errors](snapcast_servers.md#audio-source-errors).

`graph_update` is the spectrum. `frequencies` has the frequency of each band in Hz, and
`melbank` the loudness of each. The `graph_id` is `melbank_2` with the default settings, which is the
melbank that reaches the highest. With the setting `dev_mode`, the others come too, from
`melbank_0`.

### Clients

| Event | Sent when | Fields |
| --- | --- | --- |
| `client_connected` | Another client opened `/api/websocket` | `client_id`, `client_ip` |
| `client_disconnected` | The connection of such a client ended | `client_id`, `client_ip` |
| `clients_updated` | [The list of clients](websocket_client.md#the-list-of-clients) may have changed | - |
| `client_broadcast` | A client [sent a message to others](websocket_client.md#receive-messages) | `broadcast_type`, `payload` and more |
| `client_sync` | Someone called [`POST /api/clients`](websocket_client.md#post-apiclients) | `client_id` |

### Diagnostics

`virtual_diag` comes once a second for each virtual whose effect has the setting `diag` on. Times
are in seconds:

``` json
{
  "id": 1,
  "type": "event",
  "event_type": "virtual_diag",
  "virtual_id": "vrt_7k2m9x4qwe",
  "fps": 60,
  "r_avg": 0.000548,
  "r_min": 0.000292,
  "r_max": 0.001304,
  "cycle": 0.016419,
  "sleep": 0.015634,
  "phy": {"fps": 55, "ver": "0.14.4", "n": 1024, "name": "32x32", "rssi": -45, "qual": 100}
}
```

- `fps`: the frames drawn in the last second
- `r_avg`, `r_min`, `r_max`: how long the effect took to draw one of them
- `cycle`: from the end of the last frame but one to the end of the last one
- `sleep`: the part of `cycle` before the effect began to draw
- `phy`: what the WLED last said of itself, if the virtual is that of a WLED device: its frames a second,
  version, number of LEDs, name, signal in dBm and signal quality in percent. LedFx asks it about
  every 30 seconds. Each is `null` when it isn't known.

`general_diag` has a text for developers. Only the Noise effect (`noise2d`) sends it, with each frame
while its setting `test` is on. Its fields are `debug`, the text, which can have several lines, and
`scroll`, which is always `false`: show the new text in the place of the last one.

### Events that can't be subscribed to

LedFx refuses `virtual_update` and `device_update` (use `visualisation_update`), and
`resource_changed` and `dmx_heard`, which are for
[the websocket of API v2](../api_v2.md#the-websocket). `shutdown` is never sent: the
[close code](#close-code-1012-when-ledfx-stops) says it.

## Previews

### visualisation_update

The pixels of a virtual or a device while it is drawn. To get those of one light, subscribe with
`"event_filter": {"vis_id": "vrt_7k2m9x4qwe"}`.

``` json
{
  "id": 7,
  "type": "event",
  "event_type": "visualisation_update",
  "is_device": false,
  "vis_id": "vrt_7k2m9x4qwe",
  "pixels": "CgYACgcACggA",
  "shape": [1, 3]
}
```

- `is_device`: `true` for a device, `false` for a virtual
- `vis_id`: the id of the virtual or device
- `pixels`: base64 of a byte each for red, green and blue of every pixel, row by row. With the
  setting `transmission_mode` on `uncompressed`, it is three lists of numbers from 0 to 255: all
  reds, all greens, all blues.
- `shape`: `[rows, columns]`

These settings of `PUT /api/config` are for all clients:

| Setting | Default | |
| --- | --- | --- |
| `visualisation_fps` | 30 | The most frames a second for each light, 1 to 60 |
| `visualisation_maxlen` | 81 | The most pixels in a frame, 5 to 65536. A larger light is scaled down |
| `transmission_mode` | `compressed` | `compressed` or `uncompressed` |
| `ui_brightness_boost` | 0 | Makes the previews brighter, but not the lights, 0 to 1 |

### Binary frames

A subscription can ask for its frames as binary messages, whatever `transmission_mode` says. They
are a quarter smaller than base64:

``` json
{"id": 7, "type": "subscribe_event", "event_type": "visualisation_update", "event_filter": {"vis_id": "vrt_7k2m9x4qwe"}, "binary": true}
```

A frame doesn't name its light, only the subscription. So LedFx refuses the subscription without
a `vis_id` in its filter, or with an `id` that isn't from 0 to 4294967295.

A frame is a header of 12 bytes, little-endian, and then red, green and blue of each pixel, a
byte each, row by row:

| Bytes | Field |
| --- | --- |
| 0 | `0x4C` |
| 1 | the version, `1` |
| 2 | flags; bit 0 is set for a device |
| 3 | bytes per pixel, `3` |
| 4-7 | the `id` of the subscription |
| 8-9 | rows |
| 10-11 | columns |

The client has to read the JSON form too. It comes for a frame with no pixels or with more than
65535 rows or columns, and from an older LedFx, which ignores `binary`.

:::{note}
Subscribe to a light only once on a connection. LedFx keeps one frame of each light for it, so
only one of two subscriptions gets the frame.
:::

## Send sound

A client can be one of LedFx's sound inputs. LedFx sends no reply to these messages.

``` json
{"id": 1, "type": "audio_stream_start", "client": "Phone"}
{"id": 2, "type": "audio_stream_config", "client": "Phone", "data": {"sampleRate": 48000}}
{"id": 3, "type": "audio_stream_data_v2", "client": "Phone", "data": "AAD/fwAA"}
{"id": 4, "type": "audio_stream_stop", "client": "Phone"}
```

1. `audio_stream_start` adds the input. `GET /api/audio/devices` then has it as `WEB AUDIO: Phone`,
   and `PUT /api/audio/devices` chooses it.
2. `audio_stream_config` says how many samples a second the client sends, from 8000 to 384000. Without
   it, LedFx takes each message for 1/60 of a second.
3. `audio_stream_data_v2` has the samples of one channel: base64 of signed 16-bit integers,
   little-endian. `audio_stream_data` has them as a list of numbers from -1 to 1. A message can have
   up to one second of sound. LedFx leaves it out unless this input is the chosen one and an
   effect needs sound.
4. `audio_stream_stop` removes the input. The end of the connection does that too.

When no sound comes for a quarter of a second, LedFx hears silence.

## Send the song

``` json
{"id": 5, "type": "song_info", "title": "Blue Monday", "artist": "New Order", "position": 12.5, "duration": 448, "playing": true, "timestamp": 1798195410.6}
```

LedFx passes this on as a `song_detected` event to the clients that subscribed to it, and does
nothing else with it. It doesn't check the values. The fields are those of
[`song_detected`](now_playing.md#events). What is missing becomes `"Unknown"` (`title`, `artist`),
`""` (`album`), `false` (`playing`) or `null` (`thumbnail`, `position`, `duration`, `timestamp`).

## Send pictures

A binary message is a picture for the virtuals that run the
[Frontend effect](../effects/matrix/frontend.md). Numbers are little-endian:

| Bytes | Field |
| --- | --- |
| 0 | `0x01` |
| 1-2 | columns |
| 3-4 | rows |
| 5 | N, the length of the next field |
| 6 to 5+N | a name for the picture, UTF-8 |
| 6+N | M, the length of the next field |
| 7+N to 6+N+M | ignored; M can be 0 |
| from 7+N+M | red, green and blue of each pixel, a byte each, row by row |

The effect scales a picture to its light. It shows the pictures of one client, and takes those of
another when the first has sent none for 3 seconds. LedFx leaves out a message of another length, and
says so only in its log.

If the client's last `audio_stream_config` had a `bufferSize` of 1024, LedFx takes a binary message of
2048 bytes for 1024 samples of sound, unless it is a whole picture.
