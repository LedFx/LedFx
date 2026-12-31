# API v1

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

These parts have a page of their own:

```{toctree}
:maxdepth: 1

global
websocket
websocket_client
scenes
playlists
venues
assets
cache
now_playing
sendspin_servers
snapcast_servers
log
```

## Requests and answers

Bodies are JSON. LedFx reads them as JSON whatever the `Content-Type` says. The body of
a `PUT`, `POST` or `DELETE` has to be an object, unless a route below says otherwise.

Most answers have a `status`: `success` or `failed`. A failed one says why:

```json
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "Virtual with ID ghost not found"
  }
}
```

**Look at `status`, not only at the HTTP status: most failures come with a 200.** The
others are:

| HTTP status | When |
|---|---|
| 202 | An error that LedFx didn't expect |
| 400 | The body isn't JSON, or a value in it is not valid. For values, `errors` has an entry for each, with `loc`, `msg`, `type` and `input` |
| 403 | A host name or a web page that LedFx doesn't know: see [Security](../security.md) |
| 404, 405 | There is no such route, or it doesn't have this method. The answer is plain text |
| 409 | An effect with a `fallback`, for a virtual that another one streams to |
| 500 | LedFx couldn't write its config, or a device or service answered with an error |

LedFx makes the ids of what it stores: `vrt_7k2m9x4qwe` is a virtual,
`dev_0c3r8t5hzn` a device. An id says nothing about the name, and never changes.

If LedFx can't read its `config.json`, it runs in safe mode. `config_error` in
[/api/info](#apiinfo) then says why, and every change that would be saved fails.
`config_error` also says it when LedFx can't write `config.json`. Changes work on then, and LedFx
tries again every few seconds until they are saved.

## All routes

| Route | Methods | What it is for |
|---|---|---|
| `/api/assets`, `/api/assets_fixed`, `/api/assets/download`, `/api/assets/thumbnail` | | [Pictures](assets.md) |
| [`/api/audio/devices`](#apiaudiodevices) | GET, PUT | Audio inputs |
| `/api/cache/images`, `/api/cache/images/refresh` | | [The cache of pictures from the web](cache.md) |
| [`/api/check_for_updates`](#apicheck_for_updates) | GET | Whether there is a newer LedFx |
| `/api/clients` | GET, POST | [The clients of the websocket](websocket_client.md) |
| [`/api/colors`](#apicolors) | GET, POST, DELETE | Colors and gradients |
| [`/api/colors/{color_id}`](#apicolorscolor_id) | DELETE | |
| [`/api/comports`](#apicomports) | GET | Serial ports |
| [`/api/config`](#apiconfig) | GET, PUT, POST, DELETE | The settings of LedFx |
| [`/api/devices`](#apidevices) | GET, POST | Devices |
| [`/api/devices/{device_id}`](#apidevicesdevice_id) | GET, PUT, POST, DELETE | |
| [`/api/effects`](#apieffects) | GET, PUT | The running effects, and [changing many at once](global.md) |
| [`/api/effects/{effect_id}/presets`](#apieffectseffect_idpresets) | GET, PUT, DELETE | Presets of an effect |
| [`/api/effects/{effect_id}/presets/{preset_id}`](#apieffectseffect_idpresetspreset_id) | DELETE | |
| [`/api/find_devices`](#apifind_devices) | GET, POST | Search for WLEDs, and add them |
| [`/api/find_launchpad`](#apifind_launchpad) | GET | Search for a Launchpad |
| [`/api/find_lifx`](#apifind_lifx) | GET, POST | Search for LIFX lights |
| [`/api/find_openrgb`](#apifind_openrgb) | GET, POST | The devices of an OpenRGB server |
| `/api/get_gif_frames` | POST | [The frames of a picture](cache.md#apiget_gif_frames) |
| [`/api/get_nanoleaf_token`](#apiget_nanoleaf_token) | POST | Pair with a Nanoleaf |
| [`/api/info`](#apiinfo) | GET | Version, and what this LedFx can do |
| [`/api/integrations`](#apiintegrations) | GET, PUT, POST, DELETE | Integrations |
| [`/api/integrations/dmx_input/{integration_id}`](#apiintegrationsdmx_inputintegration_id) | GET, POST, DELETE | What a lighting desk does |
| [`/api/integrations/dmx_input/{integration_id}/pause`](#apiintegrationsdmx_inputintegration_idpause) | PUT | |
| [`/api/integrations/qlc/{integration_id}`](#apiintegrationsqlcintegration_id) | GET, PUT, POST, DELETE | What QLC+ is told |
| [`/api/integrations/spotify/{integration_id}`](#apiintegrationsspotifyintegration_id) | GET, PUT, POST, DELETE | Scenes that start at a place in a song |
| `/api/log` | GET, POST | [The log](log.md) |
| [`/api/migration_report`](#apimigration_report) | GET | What an update changed in the config |
| [`/api/migration_report/ack`](#apimigration_reportack) | POST | |
| [`/api/notify`](#apinotify) | PUT | Show a notification |
| `/api/now-playing` | GET, PUT | [The song that plays](now_playing.md) |
| [`/api/ping/{device_id}`](#apipingdevice_id) | GET | Ping a device |
| `/api/playlists`, `/api/playlists/{id}` | | [Playlists](playlists.md) |
| [`/api/power`](#apipower) | POST | Stop or restart LedFx |
| `/api/scenes`, `/api/scenes/{scene_id}` | | [Scenes](scenes.md) |
| [`/api/schema`](#apischema) | GET | Settings, in LedFx's own form |
| [`/api/schemas`](#apischemas), [`/api/schemas/{kind}`](#apischemaskind) | GET | Settings, as JSON Schema |
| `/api/sendspin/discover`, `/api/sendspin/servers`, `/api/sendspin/servers/{server_id}` | | [Sendspin servers](sendspin_servers.md) |
| `/api/snapcast/servers`, `/api/snapcast/servers/{server_id}` | | [Snapcast servers](snapcast_servers.md) |
| `/api/venues`, `/api/venues/{venue_id}`, `/api/venues/{venue_id}/override`, `/api/venues/{venue_id}/pause` | | [Venues: color pads](venues.md) |
| [`/api/virtuals`](#apivirtuals) | GET, PUT, POST | Virtuals |
| [`/api/virtuals/{virtual_id}`](#apivirtualsvirtual_id) | GET, PUT, POST, DELETE | |
| [`/api/virtuals/{virtual_id}/dmx_pause`](#apivirtualsvirtual_iddmx_pause) | PUT | |
| [`/api/virtuals/{virtual_id}/effects`](#apivirtualsvirtual_ideffects) | GET, PUT, POST, DELETE | The effect of a virtual |
| [`/api/virtuals/{virtual_id}/effects/delete`](#apivirtualsvirtual_ideffectsdelete) | POST | |
| [`/api/virtuals/{virtual_id}/fallback`](#apivirtualsvirtual_idfallback) | GET | End a temporary effect |
| [`/api/virtuals/{virtual_id}/presets`](#apivirtualsvirtual_idpresets) | GET, PUT, POST, DELETE | Presets, for the effect of a virtual |
| [`/api/virtuals_tools`](#apivirtuals_tools), [`/api/virtuals_tools/{virtual_id}`](#apivirtuals_toolsvirtual_id) | GET, PUT, POST | Flash, fill, calibrate |
| `/api/websocket` | GET | [The websocket](websocket.md) |

## /api/info

**GET**

```json
{
  "url": "http://127.0.0.1:8888",
  "name": "LedFx Controller",
  "version": "2.2.0",
  "github_sha": "unknown",
  "is_release": "false",
  "developer_mode": false,
  "config_error": null,
  "migration_report": null,
  "features": {
    "sendspin": true,
    "snapcast": true,
    "snapcast_flac": true,
    "now_playing": true,
    "now_playing_enabled": false
  },
  "silence_scene": {
    "enabled": false,
    "scene_id": null,
    "timeout_seconds": 5.0,
    "audio_silent": null,
    "timeout_pending": false,
    "silence_scene_active": false,
    "restoring": false,
    "state": "normal",
    "reason": null,
    "recovery_pending": false
  }
}
```

`is_release` is a string: `"true"` or `"false"`.

`features` says what this LedFx can do:

| Feature | `true` when |
|---|---|
| `sendspin` | LedFx can use Sendspin servers. That needs Python 3.12 or newer and `aiosendspin` |
| `snapcast` | Always |
| `snapcast_flac` | LedFx can play the FLAC streams of a Snapcast server. That needs libsndfile |
| `now_playing` | LedFx can read this computer's media players: on Windows and Linux, without `LEDFX_SENDSPIN_ONLY=1`. Only then does the `now_playing_enabled` setting do anything |
| `now_playing_enabled` | That setting is on |

`silence_scene` is what the scene for silence is doing. Its settings are in
[/api/config](#apiconfig).

`migration_report` says that an update of LedFx changed ids or names in the config. It
is `null` when none did. The changes themselves are in
[/api/migration_report](#apimigration_report).

```json
{
  "file": "config_migration_10_12_20261221-101500.json",
  "from": 10,
  "to": 12,
  "created": "2026-12-21T10:15:00+10:00",
  "acknowledged": false
}
```

## /api/check_for_updates

**GET**

Looks for a newer release of LedFx. `payload.reason` has the outcome. If there is one,
it is `"New LedFx version is available"` and the answer has `data`, with
`latest_version`, `release_age` in days and `release_url`. It looks for nothing when
LedFx isn't a release, runs with `--offline`, or nobody has turned the look for updates on.

## /api/migration_report

What the last update of the config changed. LedFx stores it beside
`config.json`, in the file that `/api/info` names.

**GET**

A client that keeps ids of its own, such as a browser with its order of the
virtuals, replaces them with the new ones, once for each report. `created` tells
the reports apart.

```json
{
  "status": "success",
  "migration_report": {
    "from": 10,
    "to": 12,
    "created": "2026-12-21T10:15:00+10:00",
    "backup": "config_backup_VERSION_20261221-101500.json",
    "ids": {
      "devices": { "desk": "dev_0c3r8t5hzn" },
      "virtuals": { "desk": "vrt_7k2m9x4qwe" },
      "scenes": {},
      "playlists": {},
      "integrations": {},
      "venues": {},
      "user_presets": { "rainbow": { "slow": "pst_5d9w1j3bxa" } }
    },
    "renamed": [
      { "kind": "scene", "id": "scn_2f6p0y8gvs", "from": "Evening", "to": "Evening (2)" }
    ],
    "removed": [],
    "kept": [],
    "acknowledged": false
  }
}
```

- *ids*: the new id of each thing by its old one. An id that isn't there was
  kept, or what it named is gone: compare it with what LedFx lists now. The ids
  of the user's presets are grouped by effect type.
- *renamed*: what got another name, with its new id.
- *removed*: entries and references that are gone, each with its `path` in the
  old config and the `reason`.
- *kept*: references that name nothing and stay: their `path`, the
  `reason`, and the `value`, which can be missing.
- *backup*: the config from before the update, or `null` when there is none.

The request fails when there is no report, or its file can't be read.

## /api/migration_report/ack

**POST**

Remember that the user has seen the report: `acknowledged` is then `true`. The
report stays. No request body. Fails when there is no report.

## /api/config

**GET**

The settings of LedFx, and everything it stores: devices, virtuals, scenes and so on.

To get only a part, send the name of a key as the body, or a list of them. A name that
isn't a key is left out. If none is, you get everything.

```bash
curl -X GET http://localhost:8888/api/config -d '["audio", "scenes"]'
```

The answer is the object with these keys, without a `status`.

**PUT**

Changes the settings that you send, all of them or, when one is refused, none.

```json
{
  "audio": {
    "min_volume": 0.3
  },
  "visualisation_fps": 50,
  "global_brightness": 0.8
}
```

It takes these keys:

- `host`, `port`, `port_s`, `dev_mode`, `allowed_hosts`, `allowed_origins`,
  `allow_null_origin`
- `global_brightness`, `global_transitions`, `transmission_mode`, `flush_on_deactivate`,
  `melbank_collection`
- `visualisation_fps`, `visualisation_maxlen`, `ui_brightness_boost`
- `startup_scene_id`, `startup_playlist_id`
- `scan_on_startup`, `create_segments`, `openrgb_create_segments`,
  `lifx_broadcast_address`, `lifx_discovery_timeout`
- `sendspin_always_on`, `snapcast_always_on`, `now_playing_enabled`
- `user_presets`
- the sections `audio`, `melbanks`, `wled_preferences` and `silence_scene`, each an
  object. What you don't name in a section stays as it is.

`scan_on_startup` no longer does anything: since LedFx 3.0.0, LedFx doesn't add WLEDs when it starts.
To search for WLEDs and add them, use [/api/find_devices](#apifind_devices).

[/api/schemas](#apischemas) has their types, ranges and defaults. Any other key fails.
Devices, virtuals, scenes and so on have routes of their own.

LedFx restarts when `host`, `port`, `port_s`, `dev_mode`, `global_transitions` or
`melbank_collection` changes. `payload.reason` then is
`"LedFx is restarting to apply the new configuration"`, and otherwise
`"Configuration Updated"`.

**POST**

Replaces the whole config by the one that you send, as GET returns it, and restarts
LedFx. What is missing in it, or not valid, gets its default. A config of an older LedFx
is brought up to date. One whose `schema_version` is higher than this LedFx knows is
refused with `"This config is from a newer version of LedFx; update LedFx to import it."`

LedFx first copies the current config to `config_backup_IMPORT_<timestamp>.json`
in the config directory.

**DELETE**

Resets the config to the defaults, and restarts LedFx.

:::{warning}
This deletes all devices, virtuals, scenes and settings. LedFx first copies the config
to `config_backup_DELETE_<timestamp>.json` in the config directory.
:::

## /api/power

**POST**

Stops or restarts LedFx.

```json
{
  "action": "restart",
  "timeout": 5
}
```

- `action`: `shutdown` (default) or `restart`.
- `timeout`: whole seconds to wait before that, 0 (default) to 3600.

The answer comes at once. A stop can't be cancelled. For the defaults, send `{}`: without
a body, the request fails.

## /api/notify

**PUT**

Shows a notification at the tray icon of LedFx, if it has one, and writes it to the log.
Both keys are required.

```json
{
  "title": "Party",
  "text": "The lights are ready"
}
```

## /api/audio/devices

**GET**

The audio inputs, by index, and the one that is chosen. The answer has no `status`.

```json
{
  "active_device_index": 1,
  "active_device_name": "MME: Microphone (Realtek High Definition Audio)",
  "devices": {
    "0": "MME: Microsoft Sound Mapper - Input",
    "1": "MME: Microphone (Realtek High Definition Audio)"
  }
}
```

An index can change when a device is plugged in or out. LedFx then sends the event
`audio_device_list_changed` on the [websocket](websocket.md).

**PUT**

Chooses the audio input: `{"audio_device": 1}`. An index that isn't in the list fails with
`"Invalid device index [99]"`.

## /api/comports

**GET**

The serial ports of this computer, as a list of names.

## /api/schema

**GET**

The settings of LedFx, its devices, effects and integrations, in a form of LedFx's own.
[/api/schemas](#apischemas) has the same as JSON Schema: use that one, unless you need this
form.

To get only a part, send `"audio"` or `["devices", "effects"]` as the body. The parts are
`devices`, `effects`, `integrations`, `virtuals`, `audio`, `melbanks`,
`melbank_collection`, `wled_preferences` and `core`. A name that isn't one of them is left
out. If none is, you get everything.

## /api/schemas

**GET**

The settings as JSON Schema (draft 2020-12): `audio`, `melbanks`, `melbank_collection`,
`wled_preferences`, `virtuals` and `core` are `{"schema": …}`. `devices`, `effects` and
`integrations` have such an entry for each type, with its `id`, `name` and more.
`ledfx --dump-schemas <file>` writes the same to a file.

The answer is the same each time, whatever is connected or set up.

An effect has `uses_melbank_range`: whether the `frequency_min` and `frequency_max` of its
virtual do anything for it.

A field has these marks beside the usual ones of JSON Schema:

- `x-ledfx-enum-source`: the value is one of a list that changes, so there is no
  `enum`. The mark can also be on the `items` of a list, or on `propertyNames` for the
  keys of an object. For a string, `""` means none.

  | `x-ledfx-enum-source` | The list |
  |---|---|
  | `audio_devices` | [`GET /api/audio/devices`](#apiaudiodevices) |
  | `com_ports` | [`GET /api/comports`](#apicomports) |
  | `devices` | [`GET /api/devices`](#apidevices) |
  | `playlists` | [`GET /api/playlists`](playlists.md) |
  | `scenes` | [`GET /api/scenes`](scenes.md) |
  | `virtuals` | [`GET /api/virtuals`](#apivirtuals) |

- `x-ledfx-enum-types`: only the devices of these types, such as `["wled"]`.
- `x-ledfx-picture`: `true` for a picture. It is a path in the user's [assets](assets.md)
  (`icons/led.png`), a built-in one (`builtin://flame.webp`) or an http(s) URL. `""` means
  none.
- `x-ledfx-required-when`: another setting and a value. While that one has the value,
  given or by default, this one can't be left out, `null` or `""`. The `ip_address` of an E1.31 device has
  `{"transmission": "unicast"}`.
- `readOnly`: to show, not to change. In `core`, also the lists and objects that
  [`PUT /api/config`](#apiconfig) doesn't name can't be changed there.
- `writeOnly`: a secret, such as a password or a token. v1 does return its value. v2
  never does.

A frame rate (`refresh_rate`) has the rates that LedFx draws as `examples`: 10, 12, 15, 20,
24, 30, 40, 60 and 120. Any other number becomes the next lower one, or 10: a device that you
send 94 answers 60.

## /api/schemas/{kind}

**GET**

One part of `/api/schemas`, such as `/api/schemas/effects`, as `{"effects": …}`. A part that
doesn't exist fails with `"Unknown schema kind: <kind>"`.

## /api/devices

**GET**

All devices, by id:

```json
{
  "status": "success",
  "devices": {
    "dev_0c3r8t5hzn": {
      "config": { "name": "Left", "pixel_count": 100, "refresh_rate": 60, "icon_name": "mdi:led-strip", "center_offset": 0 },
      "id": "dev_0c3r8t5hzn",
      "type": "dummy",
      "online": true,
      "virtuals": ["vrt_7k2m9x4qwe"],
      "active_virtuals": ["vrt_7k2m9x4qwe"],
      "own_virtual_id": "vrt_7k2m9x4qwe"
    }
  }
}
```

`own_virtual_id` is the virtual that LedFx made for the whole device, or `null`. `virtuals`
are all that have pixels of the device.

**POST**

Adds a device, and a virtual for it.

```json
{
  "type": "dummy",
  "config": { "name": "Left", "pixel_count": 100 }
}
```

[`GET /api/schemas/devices`](#apischemas) has the types and their settings. A WLED needs only
its `ip_address`: LedFx asks it for the rest. The answer has the new `device`, with its
`id` and `own_virtual_id`.

## /api/devices/{device_id}

**GET**

The settings of the device, such as `{"name": "Left", "pixel_count": 100, …}`, without a
`status`.

**PUT**

Changes the settings that you send: `{"config": {"pixel_count": 90}}`. The others stay.

**POST**

Connects to the device again. The address of a WLED is looked up anew. The answer has the
`virtuals` of LedFx, and whether they are `paused`.

**DELETE**

Deletes the device, its own virtual, and the virtuals that have no pixels left.

## /api/ping/{device_id}

**GET**

Pings the address of the device ten times, once a second, and then answers:

```json
{
  "max_ping": 12.4,
  "avg_ping": 4.1,
  "min_ping": 2.2,
  "packetlosspercent": 0.1
}
```

The times are in milliseconds. `packetlosspercent` is a fraction, not a percentage: 0.1 is
one of ten, and 1.0 all of them. A device without an address fails.

## /api/find_devices

**GET**

Searches the network for WLEDs, and adds each one that LedFx doesn't have. The answer
comes at once. The search goes on until the next one, or until LedFx stops, so a WLED
that starts later is added too.

A new WLED gets the name that is set in it. One that is called just "WLED" gets the end of
its MAC address too: `WLED-1A2B3C`. LedFx sends to it by DDP, or by UDP if its firmware is
too old for that. With the `create_segments` setting, each segment of the WLED gets a
virtual.

**POST**

Does the same, and needs `name_to_icon`: the icon for a WLED with a word in its name.

```json
{
  "name_to_icon": { "desk": "mdi:desk" }
}
```

## /api/find_launchpad

**GET**

The first Launchpad that is plugged in, as `data`:

```json
{
  "status": "success",
  "payload": { "type": "info", "reason": "Found launchpad" },
  "data": "Launchpad X"
}
```

Without one, the request succeeds too: the `reason` is `"No launchpad found"`, and there is
no `data`.

## /api/find_lifx

**GET**

Searches the network for LIFX lights. Query parameters, all optional:

-   `method`: `udp` (default), `mdns` or `both`.
-   `discovery_timeout`: seconds to listen for answers, above 0 and at most
    300 (default: the `lifx_discovery_timeout` setting).
-   `broadcast_address`: IPv4 broadcast address for `udp` (default:
    the `lifx_broadcast_address` setting).
-   `add`: `true` adds each light that LedFx doesn't have.

The request takes at most `discovery_timeout` plus 5 seconds.

```json
{
  "method": "both",
  "devices": [
    {
      "device_type": "lifx",
      "category": "matrix",
      "lifx_type": "CeilingLight",
      "label": "Living Room",
      "serial": "d073d5xxxxxx",
      "ip": "192.0.2.100",
      "added": false,
      "discovery_method": "mdns"
    }
  ]
}
```

With `add=true`, a light that LedFx has already also has `existing_name`.

**POST**

Asks the light at one address what it is: `{"ip_address": "192.0.2.100"}`. The answer has
the same fields, without `added` and `discovery_method`.

## /api/find_openrgb

The devices of an OpenRGB server.

**GET**

Asks the server at 127.0.0.1:6742.

**POST**

Asks another one. Both keys are optional.

```json
{
  "server": "192.0.2.100",
  "port": 6742
}
```

The answer to both:

```json
{
  "status": "success",
  "devices": [
    { "name": "ASRock Z370 Gaming K6", "type": 0, "id": 0, "leds": 1 },
    { "name": "Razer Deathadder V2", "type": 6, "id": 2, "leds": 2 }
  ]
}
```

If the server doesn't answer, the `status` is `success` all the same. There are no
`devices` then, and `payload` has the type `warning` and a `reason` that starts with
`"Unable to connect to OpenRGB server at 127.0.0.1:6742"`.

## /api/get_nanoleaf_token

**POST**

Asks a Nanoleaf for the token that LedFx needs to use it. Both keys are required.

```json
{
  "ip_address": "192.0.2.100",
  "port": 16021
}
```

First bring the Nanoleaf into pairing mode: hold its power button for 5 to 7 seconds, until
its white light moves back and forth.

```json
{
  "auth_token": "<the token>"
}
```

Out of pairing mode, the request fails with HTTP status 500 and
`"Nanoleaf did not return a token: is it in pairing mode?"`.

## /api/virtuals

**GET**

All virtuals, by id, and whether they are all `paused`:

```json
{
  "status": "success",
  "virtuals": {
    "vrt_7k2m9x4qwe": {
      "config": { "name": "Left", "mapping": "span", "max_brightness": 1.0, "rows": 1 },
      "id": "vrt_7k2m9x4qwe",
      "is_device": "dev_0c3r8t5hzn",
      "part_of": null,
      "auto_generated": false,
      "segments": [["dev_0c3r8t5hzn", 0, 99, false]],
      "pixel_count": 100,
      "active": true,
      "streaming": false,
      "last_effect": "energy",
      "dmx_mapped": false,
      "dmx_paused": false,
      "effect": { "type": "energy", "name": "Energy", "config": { "brightness": 1.0 } }
    }
  },
  "paused": false
}
```

The two `config` are cut short here.

- `is_device`: the id of the device, if this is a device's own virtual. Else `false`.
- `part_of`: the part of a device that LedFx made this virtual for, such as a WLED segment:
  `{"device_id": "dev_0c3r8t5hzn", "part": "segment-0"}`. `part` is `null` when LedFx can't tell
  which one it is. `part_of` is `null` for any other virtual.
- `streaming`: another virtual sends to the device of this one.
- `effect`: `{}` when none runs.
- `dmx_mapped`, `dmx_paused`: whether a [lighting desk](../howto/soundswitch_dmx.md) controls
  it, and whether that is off for now.

**PUT**

Pauses all virtuals, or lets them go on if they are paused. No body. The answer has
`paused`.

**POST**

Makes a virtual: `{"config": {"name": "Shelf"}}`. With the `id` of a virtual, it changes that
one: `{"id": "vrt_7k2m9x4qwe", "config": {"max_brightness": 0.5}}`. Settings that you don't
name stay as they are. The answer has the `virtual`. A new one has no pixels until you give
it [segments](#apivirtualsvirtual_id).

## /api/virtuals/{virtual_id}

**GET**

One virtual, as in the list, under its id: `{"status": "success", "vrt_7k2m9x4qwe": {…}}`.

**PUT**

Switches the virtual on or off: `{"active": false}`. It takes only `true` and `false`. Without
a running effect, `true` starts the last one again. It fails if the virtual never had an effect,
or has no segments.

**POST**

Sets the segments: which pixels the virtual has. The effect runs over them in their order.

```json
{
  "segments": [
    ["dev_0c3r8t5hzn", 0, 49, false],
    ["dev_9b2f7j4mxs", 0, 99, false],
    ["dev_0c3r8t5hzn", 50, 99, false]
  ]
}
```

A segment is the id of a device, its first pixel, its last pixel (included), and whether to
turn it around. Pixels past the end of the device are cut off. The example has the devices
Left and Right, with 100 pixels each:

```text
[---first 50px of effect---][---last 50px of effect---] [---------------middle 100px of effect----------------]
[----------------------Left (100px)-------------------] [----------------------Right (100px)------------------]
```

With the id `"gap"`, a segment is a gap: pixels of the effect that go to no device, such as
the empty cells of a matrix. Only the number of pixels from start to end counts. The gaps
of a virtual have at most 262144 pixels together. An id that starts with `gap-` is a gap
too, and is stored as `gap`.

**DELETE**

Deletes the virtual. If it is a device's own virtual, the device goes too.

## /api/virtuals/{virtual_id}/dmx_pause

**PUT**

`{"paused": true}`: a lighting desk leaves this virtual alone. `false` ends that. See
[the pause of the integration](#apiintegrationsdmx_inputintegration_idpause).

## /api/virtuals/{virtual_id}/effects

**GET**

The running effect: `{"effect": {"type": "energy", "name": "Energy", "config": {…}}}`, or
`{"effect": {}}`. The answer has no `status`.

**POST**

Starts an effect.

```json
{
  "type": "energy",
  "config": { "blur": 2.0 }
}
```

`config` has the settings to start with, and the others get their defaults. Without
`config`, the effect gets the settings that it last had on this virtual. With
`"RANDOMIZE"` as `config`, its switches, choices and numbers are random. Colors, brightness
and background get their defaults.

**PUT**

Changes the settings that you send: `{"config": {"blur": 4.0}}`. The others stay. It fails if
no effect runs. With `"RANDOMIZE"` as `config`, the switches, choices and numbers get random
values, and the brightness and the colors stay. With the `type` of another effect, that one is
started.

The answer to both has the `effect`, as GET has it.

**DELETE**

Ends the effect.

The effect types `multiBar`, `pitchSpectrum` and `singleColor` are called `multi_bar`,
`pitch_spectrum` and `single_color` since LedFx 3.0.0. API v1, the event filters of the
websocket and MQTT take the old names too. The answers have the new ones.

### Fallback effects

A `fallback` in the POST or PUT makes the effect a temporary one. The effect from before
comes back after it, for example when a song title was shown.

```json
{
  "type": "texter2d",
  "config": { "text": "Around the World", "text_effect": "Side Scroll" },
  "fallback": 20
}
```

`fallback` is a number of seconds, or `true` for 300. The effect ends after that time, when
the text of `texter2d` has scrolled through once, or by a call of
[`/fallback`](#apivirtualsvirtual_idfallback), for example when a button is let go.

A virtual that the temporary effect paused, because both are on the same
pixels, runs again when it ends. One that somebody started, paused, cleared
or deleted meanwhile is left alone. Nothing comes back when another effect
replaces the temporary one, or when it is cleared.

A PUT for the effect that runs makes it a temporary one only if it changes a color, and
the effect blends colors. With any other change, the `fallback` is ignored.

## /api/virtuals/{virtual_id}/fallback

**GET**

Ends the temporary effect now, and brings back the one from before. It succeeds also when
there is none.

## /api/virtuals/{virtual_id}/effects/delete

**POST**

Forgets the settings that the virtual keeps for an effect type: `{"type": "energy"}`. If that
effect runs, it ends. If the virtual has no settings for it, nothing changes, and the
request succeeds.

## /api/virtuals/{virtual_id}/presets

**GET**

The presets for the effect that runs. It fails if none does.

```json
{
  "status": "success",
  "virtual": "vrt_7k2m9x4qwe",
  "effect": "single_color",
  "ledfx_presets": {
    "reset": { "name": "reset", "config": { "color": "#ff0000" }, "active": false },
    "blue": { "name": "Blue", "config": { "color": "#0000ff" }, "active": true }
  },
  "user_presets": {
    "pst_5d9w1j3bxa": { "name": "Pink", "config": { "color": "#ff00ff" }, "active": false }
  }
}
```

`ledfx_presets` come with LedFx; `reset` has the defaults. `user_presets` are the user's own.
`active` says whether the effect has the settings of the preset now. The `config` are cut
short here.

**PUT**

Sets the effect of the virtual to a preset. All keys are required. The answer has the
`effect`.

```json
{
  "category": "user_presets",
  "effect_id": "single_color",
  "preset_id": "pst_5d9w1j3bxa"
}
```

**POST**

Saves the settings of the running effect as a preset of the user: `{"name": "Pink"}`. A preset
of this effect that has the name already is replaced. The answer has the `preset`, with its
`id`.

**DELETE**

Ends the effect, as `DELETE …/effects` does. It deletes no preset:
[`/api/effects/{effect_id}/presets`](#apieffectseffect_idpresets) does.

## /api/virtuals_tools

Tools for all virtuals at once.

**GET**

Names the tools, in a text.

**POST**

Only for `oneshot`: flashes all active virtuals in a color, over what they show.

```json
{
  "tool": "oneshot",
  "color": "white",
  "ramp": 10,
  "hold": 200,
  "fade": 2000,
  "brightness": 1
}
```

- `color`: any color that LedFx knows. Default: white.
- `ramp`, `hold`, `fade`: how long it takes to come, stays and takes to go, in milliseconds.
  Default: 0.
- `brightness`: 0 to 1. Default: 1. A number outside that is taken as 0 or 1.

A value that isn't valid is a 400. A flash doesn't end the ones before it. A virtual has at
most 64 at a time.

**PUT**

- `{"tool": "force_color", "color": "blue"}` fills each device's own virtual with a color. An
  effect that runs draws over it at once.
- `{"tool": "oneshot"}` ends all flashes. It fails if there is none.

The answer to POST and PUT names the tool: `{"status": "success", "tool": "oneshot"}`.

## /api/virtuals_tools/{virtual_id}

Tools for one virtual.

**GET**

Names the tools, in a text.

**POST**

`oneshot`, as for [all virtuals](#apivirtuals_tools). It fails with `"oneshot failed"` if the
virtual is not active, or has 64 flashes already.

**PUT**

- `{"tool": "force_color", "color": "blue"}` and `{"tool": "oneshot"}`, as for
  [all virtuals](#apivirtuals_tools).
- `{"tool": "calibration", "mode": "on"}` shows the segments instead of the effect: red, green,
  blue, cyan, magenta and yellow, one after another. The other pixels of the devices are
  black. `"off"` ends it, and so does a restart.
- `{"tool": "highlight", "device": "dev_0c3r8t5hzn", "start": 0, "stop": 49}` lights a part of a
  device white, during calibration. `stop` is included. `"flip": true` turns the pattern
  around. `{"tool": "highlight", "state": false}` ends it.
- `{"tool": "copy", "target": ["vrt_1z6v9g5efs", "vrt_8c4t0r2jhm"]}` gives the running effect
  and its settings to other virtuals. It fails if no effect runs here, or if it could copy
  to none of them.

## /api/effects

**GET**

The running effects, by the id of the virtual:

```json
{
  "status": "success",
  "effects": {
    "vrt_7k2m9x4qwe": {
      "effect_type": "energy",
      "effect_config": { "blur": 4.0 }
    }
  }
}
```

[`GET /api/schemas/effects`](#apischemas) has the effects that there are.

**PUT**

Changes many virtuals at once. `action` is one of:

- `clear_all_effects`: end all effects. They come back when LedFx restarts.
- `apply_global` and `apply_global_effect`: see [Global Configuration API](global.md).

## /api/effects/{effect_id}/presets

The presets of an effect type, such as `energy`.

**GET**

`ledfx_presets` and `user_presets`, as for [a virtual](#apivirtualsvirtual_idpresets), without
`active`.

**PUT**

Renames a preset of the user.

```json
{
  "category": "user_presets",
  "preset_id": "pst_5d9w1j3bxa",
  "name": "Hot pink"
}
```

**DELETE**

Deletes a preset of the user.

```json
{
  "category": "user_presets",
  "preset_id": "pst_5d9w1j3bxa"
}
```

With the category `ledfx_presets`, both fail with
`"Built-in LedFx presets are read-only"`.

## /api/effects/{effect_id}/presets/{preset_id}

**DELETE**

Deletes a preset of the user, without a body.

## /api/colors

**GET**

The colors and gradients that come with LedFx, and the user's own. The answer has no
`status`.

```json
{
  "colors": {
    "builtin": { "red": "#ff0000" },
    "user": { "my_red_color": "#ee1100" }
  },
  "gradients": {
    "builtin": { "Ocean": "linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(0, 0, 255) 100%)" },
    "user": { "my_gradient": "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)" }
  }
}
```

**POST**

Saves colors and gradients. One that has the name already is replaced.

```json
{
  "my_red_color": "#ee1100",
  "my_gradient": "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
}
```

Each color of a gradient needs its place in percent. If one entry is refused, nothing is
saved, and the reason names it:

-   `"Cannot overwrite built-in color: red"` (or `gradient`)
-   `"my_thing is not a valid color or gradient"`

A light can follow a saved gradient: one that was given it by its name (see
[apply_global](global.md#apply_global)), or that had a gradient equal to it when LedFx was
updated to 3.0.0. Give the entry another value, and the light changes too. The
settings of an effect always show the value.

**DELETE**

Deletes the colors and gradients in a list: `["my_red_color", "my_gradient"]`. If one can't be
deleted, none is:

-   `"Cannot delete built-in color or gradient: red"`
-   `"Color or gradient ghost not found"`
-   `The gradient "my_gradient" is used by virtual "Desk"`, when a light, a scene or a preset
    follows it

## /api/colors/{color_id}

**DELETE**

Deletes one color or gradient, without a body.

## /api/integrations

**GET**

All integrations, by id. Each has `id`, `type`, `active`, `status`, `beta`, `data` and
`config`. To get one of these only, send its name: `{"info": "status"}`.

`status` is 0 for disconnected, 1 for connected, 2 for disconnecting and 3 for connecting.

**PUT**

Switches an integration on, or off if it is on: `{"id": "int_4n8q2z6rdk"}`.

**POST**

Makes an integration, which is off at first. [`GET /api/schemas/integrations`](#apischemas)
has the types and their settings. The answer doesn't have the new id: read the list.

```json
{
  "type": "qlc",
  "config": {
    "name": "myQLC+",
    "description": "QLC Test",
    "ip_address": "127.0.0.1",
    "port": 9999
  }
}
```

With the `id` of an integration, it gets the new `config`. `type` is needed then too, and
can't change. One that was on connects again, and one that was off stays off. A setting that
you leave out goes back to its default, except `tls` and `ca_certificate` of an MQTT
integration, which keep their values.

**DELETE**

Deletes an integration, with all its settings and data: `{"id": "int_4n8q2z6rdk"}`.

## /api/integrations/qlc/{integration_id}

What QLC+ is told when something happens in LedFx: its *listeners*. LedFx needs QLC+ 5.2
or newer, with its web access switched on and without a login.

**GET**

- *event_types*: the events that a listener can wait for, and the values for the
  `event_filter` of each. Scenes and effects are listed by name.
- *qlc_widgets*: what can be set in QLC+, as `[id, type, name]`. LedFx has to be connected
  to it. By type:
  - `Buttons` are pressed (255) or let go (0). A button that QLC+ shows
    only while it is held ("flash") needs both. Every other button acts on
    either value, so 0 switches a toggle button once more.
  - `Audio Triggers` are off (0) or on (255).
  - `Sliders` take 0 to 255.
- *qlc_listeners*: the listeners, as `[event_type, event_filter, active, qlc_payload]`.

**POST**

Adds a listener. If there is one with the same `event_type` and `event_filter`, it is
replaced. `qlc_payload` has the values for the widgets, by id.

```json
{
  "event_type": "scene_activated",
  "event_filter": { "scene_id": "scn_5h2k9w7qxc" },
  "qlc_payload": { "0": 255, "1": 255, "2": 169 }
}
```

`scene_id` takes the id of a scene or its name, and `effect_name` the name of an effect.
LedFx stores the id of the scene and the type of the effect, so a new name changes nothing.

**PUT**

Switches a listener off, or on again. Send its `event_type` and `event_filter`.

**DELETE**

Deletes a listener. Send its `event_type` and `event_filter`.

## /api/integrations/dmx_input/{integration_id}

The channel mappings of a DMX Input integration. See
[Control LedFx from SoundSwitch](../howto/soundswitch_dmx.md) for what they do.

**GET**

The mappings, the latest DMX of each universe, and the venues and virtuals to choose from:

```json
{
  "mappings": [
    {
      "id": "dmx_6t1c8m3hvp",
      "name": "Red button",
      "type": "trigger",
      "universe": 0,
      "channels": [1],
      "venue_id": "ven_3f8p1n6ybd",
      "pad_index": 0,
      "on_threshold": 128,
      "off_threshold": 96
    },
    {
      "id": "dmx_2x7r5k0wjg",
      "type": "color",
      "channels": [2, 3, 4],
      "virtual_id": "vrt_8c4t0r2jhm"
    },
    {
      "id": "dmx_9d4b6s1nqz",
      "type": "fixture",
      "channels": {"dimmer": 1, "r": 2, "g": 3, "b": 4},
      "virtual_id": "vrt_1z6v9g5efs",
      "strobe_probability": 1.0
    }
  ],
  "live_dmx": {"0": [255, 0, 0]},
  "venues": {},
  "virtuals": {"vrt_8c4t0r2jhm": "Left wall", "vrt_1z6v9g5efs": "Right wall"}
}
```

A `trigger` presses a pad, a `color` mapping gives a color, and with a `fixture` mapping the
virtual or venue is a lamp of the desk. With a `strobe_probability` below 1, that lamp leaves out some
flashes when the desk strobes, so that several lamps don't flash in step: 0.7 shows about
seven of ten.

Channels count from 1; 0 is no channel. Universes count from 0. A `color` or
`fixture` mapping has a `virtual_id` or a `venue_id`. `"active": false`
switches a mapping off. Other keys are kept as they are. LedFx gives each
mapping its `id`, and takes none that you send. It stays when the mapping is replaced.

**POST**

Adds a mapping: `{"mapping": {…}}`. With an `index` (from 0), it replaces
the mapping at that place: `{"mapping": {…}, "index": 2}`

**DELETE**

Deletes the mapping at `{"index": 2}`

## /api/integrations/dmx_input/{integration_id}/pause

**PUT**

`{"paused": true}` mutes every mapping: the lights go back to their effects at
once, and LedFx keeps listening. `false` ends it. To mute the DMX input for one
venue or one virtual, use `PUT /api/venues/{venue_id}/pause` or
`PUT /api/virtuals/{virtual_id}/dmx_pause` with the same body. All three are
kept when LedFx restarts.

## /api/integrations/spotify/{integration_id}

Song triggers: a scene that starts when a song comes to a place.

**GET**

The triggers, by scene:

```json
{
  "scn_5h2k9w7qxc": {
    "name": "Party",
    "347956287364597-43764": ["347956287364597", "Really Cool Song", 43764]
  }
}
```

A trigger's id is `<song_id>-<song_position>`.

**POST**

Adds a trigger. All keys are required.

```json
{
  "scene_id": "scn_5h2k9w7qxc",
  "song_id": "347956287364597",
  "song_name": "Really Cool Song",
  "song_position": 43764
}
```

A place in a song starts one scene. If it has a trigger already, the request fails with
`"Trigger <id> already belongs to scene <scene>; use PUT to move it"`.

**PUT**

Moves a trigger to another scene. Takes the same body as POST.

**DELETE**

Deletes a trigger: `{"trigger_id": "347956287364597-43764"}`.
