# REST API

The REST APIs are undergoing active development, so some of the below
APIs may change in time. APIs marked as (upcoming) are yet to be added.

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

## /api/info

Information about LedFx

**GET**

Returns basic information about the LedFx instance as JSON, including a `features` object indicating which optional capabilities are available on this backend.

``` json
{
  "url": "http://127.0.0.1:8888",
  "name": "LedFx Controller",
  "version": "2.1.5",
  "github_sha": "unknown",
  "is_release": "false",
  "developer_mode": false,
  "config_error": null,
  "migration_report": null,
  "features": {
    "sendspin": true,
    "snapcast": true,
    "now_playing": true,
    "now_playing_enabled": false
  }
}
```

`migration_report` says that an update of LedFx changed ids or names in the
config. It is `null` when none did:

``` json
{
  "file": "config_migration_10_12_20261221-101500.json",
  "from": 10,
  "to": 12,
  "created": "2026-12-21T10:15:00+10:00",
  "acknowledged": false
}
```

The changes themselves are in [/api/migration_report](#apimigration_report).

### Features

The `features` object provides boolean flags for optional backend capabilities that may not be available in all environments. Frontends should query this on startup to conditionally show or hide UI sections.

| Feature | Description | Requirement |
|---------|-------------|-------------|
| `sendspin` | Sendspin synchronized multi-room audio integration | Python 3.12+ and `aiosendspin` package |
| `snapcast` | Snapcast client audio source | Always available (FLAC streams need libsndfile) |
| `now_playing` | LedFx can read this computer's media players, so the `now_playing_enabled` setting has an effect | Windows or Linux, and not `LEDFX_SENDSPIN_ONLY=1` |
| `now_playing_enabled` | The user turned that on | The `now_playing_enabled` setting |

When a feature is `false`, the corresponding API endpoints will return error responses and the frontend should hide the related UI.

## /api/migration_report

What the last update of the config changed. LedFx stores it beside
`config.json`, in the file that `/api/info` names.

**GET**

A client that keeps ids of its own, such as a browser with its order of the
virtuals, replaces them with the new ones, once for each report. `created` tells
the reports apart.

``` json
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
report stays. No request body.

## /api/config

Endpoint for managing LedFx Configuration

**GET**

Returns the current configuration for LedFx as JSON A GET with no
request body will return LedFx\'s full configuration.

You may instead ask for any number of the config keys:

-   *host*
-   *port*
-   *port_s*
-   *dev_mode*
-   *configuration_version*
-   *schema_version*
-   *scan_on_startup*
-   *visualisation_fps*
-   *visualisation_maxlen*
-   *audio*
-   *melbanks*
-   *wled_preferences*
-   *devices*
-   *virtuals*
-   *integrations*
-   *scenes*
-   *user_presets*
-   *ledfx_presets*
-   *flush_on_deactivate*

example: Get LedFx audio configuration

``` json
"audio"
```

example: Get LedFx audio, devices, and scenes configuration

``` json
["audio", "devices", "scenes"]
```

**PUT**

Updates LedFx configuration with any permitted keys. LedFx will handle
the update and restart if necessary. Generally, updating any core config
key will trigger a restart.

example:

``` json
{
  "audio": {
    "min_volume": 0.3
  },
  "dev_mode": true,
  "visualisation_fps": 50,
  "port": 8080
}
```

**POST**

Set full LedFx config. You must provide a full, valid config. LedFx will
restart to apply the config. To simply update a part of the config, use
PUT

LedFx first copies the current config to `config_backup_IMPORT_<timestamp>.json`
in the config directory. A config from a newer LedFx, one whose
`schema_version` is higher than this LedFx knows, is refused with
`"This config is from a newer version of LedFx; update LedFx to import it."`
The full config that GET returns names its `schema_version`.

**DELETE**

Resets LedFx\'s config to default values and restarts.

*Warning* This deletes all your devices, settings, etc. The previous config is
first copied to `config_backup_DELETE_<timestamp>.json` in the config directory.

## /api/log

LedFx Logging

**GET**

Opens a websocket connection through which realtime LedFx logging info
will be sent.

## /api/power

**POST**

Shuts down or restarts LedFx.

``` json
{
    "action": "restart",
    "timeout": 5
}
```

-   `action`: `shutdown` (default) or `restart`.
-   `timeout`: whole seconds to wait before stopping, 0 (default) to 3600.

The reply (`{"status": "success"}`) is sent at once and the stop runs after
`timeout` seconds. It cannot be cancelled. Any other `action` or `timeout`
fails (HTTP 200, `status: failed`) and nothing is scheduled.

## /api/audio/devices

Query and manage audio input devices

**GET**

Returns a list of all available audio input devices and the currently active device index.

**Note:** The device list is automatically refreshed when the system detects audio device changes (devices added/removed). When an `audio_device_list_changed` WebSocket event is received, calling this endpoint will return the updated device list.

example response:

``` json
{
  "status": "success",
  "active_device_index": 1,
  "devices": {
    "0": "Microsoft Sound Mapper - Input",
    "1": "Microphone (Realtek High Definition Audio)",
    "2": "Stereo Mix (Realtek High Definition Audio)"
  }
}
```

**PUT**

Set the audio input device to use for audio processing.

Request body must contain the `audio_device` key with a valid device index.

example request:

``` json
{
  "audio_device": 2
}
```

Returns success if the device was successfully set:

``` json
{
  "status": "success"
}
```

Returns an error if an invalid device index is provided:

``` json
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "Invalid device index [99]"
  }
}
```

## /api/schema

LedFx Schema Api

**GET /api/schema**

Get JSON schemas specifically defining the kind of data LedFx\'s API
expects. A GET with no request body will return all of LedFx\'s schemas
LedFx uses schemas to validate the following:

-   *devices*
-   *effects*
-   *integrations*
-   *virtuals*
-   *audio*
-   *melbanks*
-   *wled_preferences*
-   *core*

Like with the /api/config endpoint, you may instead ask for spefific
schemas

example: Get LedFx audio schema

``` json
"audio"
```

example: Get LedFx devices and effects schema

``` json
["devices", "effects"]
```

There is no `/api/schema/<schema_type>` route: select schemas with the
request body above, or use /api/schemas/\<kind\>.

Effect schema entries include `uses_melbank_range`, a boolean capability flag
for frontends. When `true`, the effect consumes melbank data through the
virtual frequency range, so `frequency_min` and `frequency_max` controls are
meaningful for that effect. When `false`, frontends can hide those virtual
frequency controls for the selected effect.

The legacy /api/schema shape above is kept for older frontends. New clients
should use /api/schemas.

## /api/schemas

LedFx JSON Schema Api

**GET /api/schemas**

Returns the config schemas as plain pydantic JSON Schema (draft 2020-12): the
*audio*, *melbanks*, *melbank_collection*, *wled_preferences*, *virtuals* and
*core* schemas, plus one entry per device, effect and integration type. Each
kind is `{"schema": ...}`; the plugin kinds (*devices*, *effects*,
*integrations*) are keyed by type, and each entry adds metadata such as `id`,
`name` and `category`. The schemas describe shape only (types, ranges,
defaults and static enums). They do not depend on connected hardware or
configured instances, so a running LedFx returns the same schemas on every
request. Only the frame rate `examples` and defaults depend on the machine's
clock. `ledfx --dump-schemas <file>` writes the same content.

A field that holds the id of a live instance has no `enum`. It carries
`x-ledfx-enum-source` instead; read its options from the matching endpoint.
The marker can also sit on array `items` (a list of ids) or on
`propertyNames` (the keys of a map, such as a scene's virtuals), so clients
must check those as well as properties:

| x-ledfx-enum-source | Options from |
|---------------------|--------------|
| `audio_devices` | GET /api/audio/devices |
| `virtuals` | GET /api/virtuals |
| `com_ports` | GET /api/comports |
| `scenes` | GET /api/scenes |
| `playlists` | GET /api/playlists |
| `devices` | GET /api/devices |

For these string fields `""` means none: no COM port, no blender layer, no
startup scene or playlist.

A field with `x-ledfx-picture: true` takes a picture: a path in the user's assets
(`icons/led.png`), a built-in one (`builtin://skull.gif`) or an http(s) URL. `""`
means none.

`x-ledfx-required-when` names another setting and a value: while that one has
the value (or is not set and that is its default), this one can't be left out,
`null` or `""`. An E1.31 device's `ip_address` has `{"transmission": "unicast"}`.

Frame rates (`refresh_rate`) are an integer with `examples` listing the rates
this machine can deliver. Any integer is accepted: below the fastest rate it
is rounded up to the next available rate, and above it it is clamped down to
the fastest rate.

A field with `readOnly: true` is shown but not editable. For *audio*,
*melbanks*, *melbank_collection*, *wled_preferences* and *core* this replaces
the legacy `permitted_keys` list: every other scalar field there is editable
through /api/config. Of the non-scalar core fields, only `melbank_collection`,
`user_presets` and the *audio*, *melbanks* and *wled_preferences* sections are
written through /api/config; the other collections (devices, virtuals, scenes,
playlists, integrations, …) have their own endpoints. Effects keep `permitted_keys`, `hidden_keys` and
`advanced_keys` as metadata on their entry.

A field with `writeOnly: true` is a secret, such as a password or a token: show
it as one. v1 does return its value; v2 never does.

## /api/schemas/\<kind\>

**GET /api/schemas/\<kind\>**

Returns one kind from /api/schemas, for example *effects* or *core*, as
`{kind: entry}`, where entry is that kind's value in /api/schemas.

An unknown kind fails with
`{"status": "failed", "payload": {"type": "error", "reason": "Unknown schema kind: <kind>"}}`.

## /api/devices

Query and manage devices connected to LedFx

**GET**

Get configuration of all devices

`own_virtual_id` is the id of the device's own virtual, or `null` when it has
none. Use it to find the virtual: its id may differ from the device's.

**POST**

Adds a new device to LedFx based on the provided JSON configuration

## /api/devices/\<device_id\>

Query and manage a specific device with the matching *device_id* as JSON

**GET**

Returns information about the device

**PUT**

Modifies the information pertaining to the device and returns the new
device as JSON

**DELETE**

Deletes a device with the matching *device_id*

## /api/find_devices

Find and add all WLED devices on the LAN.

**POST**

For unregisted WLED devices, reads config direct from WLED remote device
Will default the remote protocol to DDP, unless WLED device build is
prior to DDP support, in which case it will default to UDP If device
name has not been over ridden in WLED itself, then name will be
generated from WLED-\<6 digits of MAC Address\> Additionally ledfx
virtuals will be created for all virtuals defined on the WLED device
itself

Returns success as this is only a trigger action, device registration is
handled by the back end

## /api/find_launchpad

**GET**

Returns the name of the first Launchpad device discovered on the system

example:

``` json
{
    "status": "success",
    "device": "Launchpad X"
}
```

if no device is found will return an error

``` json
{
    "status": "error",
    "error": "Failed to find launchpad"
}
```

## /api/find_lifx

**GET**

Discovers LIFX devices on the local network. Query parameters, all optional:

-   `method`: `udp` (default), `mdns` or `both`. `both` runs the two scans
    at the same time and merges the results (mDNS devices first).
-   `discovery_timeout`: seconds to listen for replies, above 0 and at most
    300 (default: the `lifx_discovery_timeout` setting).
-   `broadcast_address`: IPv4 broadcast address for UDP discovery (default:
    the `lifx_broadcast_address` setting).
-   `add`: `true` adds each discovered device that is not already
    configured.

The request takes at most `discovery_timeout` plus 5 seconds; a scan still
running then is stopped and its devices are left out.

``` json
{
    "method": "both",
    "devices": [
        {
            "device_type": "lifx",
            "category": "matrix",
            "lifx_type": "CeilingLight",
            "label": "Living Room",
            "serial": "d073d5xxxxxx",
            "ip": "192.168.1.100",
            "added": false,
            "discovery_method": "mdns"
        }
    ]
}
```

**POST**

Detects the LIFX device at `ip_address` and returns the same device fields.

``` json
{
    "ip_address": "192.168.1.100"
}
```

## /api/find_openrgb

Returns all found openRGB devices registered with the openRGB server

**GET**

The GET call uses default values of 127.0.0.1:6742 for the openRGB
server

**POST**

JSON parameters are supported as follows:

| \'\*\*server\*\*\' (optional): IP address of openRGB server, a default
  value of 127.0.0.1 will be used
| \'\*\*port\*\*\' (optional): Port to be used for openRGB server, a
  default value of 6742 will be used

``` json
{
  "server": "1.2.3.4",
  "port": 1234
}
```

example reponse:

``` json
{
    "status": "success",
    "devices": [
        {
            "name": "ASRock Z370 Gaming K6",
            "type": 0,
            "id": 0,
            "leds": 1
        },
        {
            "name": "ASUS ROG STRIX 3080 O10G V2 WHITE",
            "type": 2,
            "id": 1,
            "leds": 22
        },
        {
            "name": "Razer Deathadder V2",
            "type": 6,
            "id": 2,
            "leds": 2
        }
    ]
}
```

if no devices are found an empty array will be returned

example:

``` json
{
    "status": "success",
    "devices": []
}
```

if the openRGB server is not found an error will be returned

example:

``` json
{
    "status": "error",
    "error": "timed out"
}
```

## /api/get_nanoleaf_token

**POST**

REST end-point for requesting auth token from Nanoleaf. Ensure that the
Nanoleaf controller is in pairing mode. Long press the power button on
the controller for 5-7 seconds. White LEDs will scan back and forth to
indicate pairing mode.

Returns the auth token as a string

``` json
{
    "auth_token":"N7knmECvfRjoBlahBlah1Gsn5K5HcxHy"
}
```

If the Nanoleaf controller is present but not in pairing mode will
return an error message

``` json
{
    "error":"{ip}:{port}: Ensure Nanoleaf controller is in pairing mode"
}
```

## /api/get_gif_frames

See the [Images and Cache APIs](cache.md) documentation for complete details on image retrieval endpoints, security features, and cache management.

## /api/effects

Query and manage all effects

**GET**

Returns all the effects currently created in LedFx as JSON

## /api/colors

Query and manage colors and gradients

**GET**

Returns all colors and gradients (both builtin and user-defined)

``` json
{
  "colors": {
    "builtin": {
      "red": "#ff0000",
      "green": "#00ff00"
    },
    "user": {
      "my_custom_color": "#ff00ff"
    }
  },
  "gradients": {
    "builtin": {
      "rainbow": "linear-gradient(...)"
    },
    "user": {
      "my_gradient": "linear-gradient(...)"
    }
  }
}
```

**POST**

Creates or updates user-defined colors or gradients

``` json
{
  "my_red_color": "#ff0000",
  "my_gradient": "linear-gradient(90deg, #ff0000, #0000ff)"
}
```

A light can follow a saved gradient: one that was given it by its name (see
[apply_global](global.md)), or that had a gradient equal to it when LedFx was
updated to 3.0.0. Give the entry another value, and the light changes too. The
settings of an effect always show the value.

Built-in colors and gradients cannot be overwritten. Every entry is checked
before anything is saved; if one is refused, nothing is saved and the reply
names it (HTTP 200, `status: failed`):

-   `"Cannot overwrite built-in color: red"` (or `gradient`)
-   `"my_thing is not a valid color or gradient"`

**DELETE**

Deletes user-defined colors or gradients (legacy endpoint, requires JSON body)

``` json
["my_red_color", "my_gradient"]
```

If any name is a built-in (`"Cannot delete built-in color or gradient:
red"`) or does not exist (`"Color or gradient ghost not found"`), the reply
fails with that reason and nothing is deleted. The same goes for one that a
light, a scene or a preset follows (`"The gradient "my_gradient" is used by
virtual "Desk""`).

## /api/colors/\<color_id\>

Delete a specific color or gradient by ID

**DELETE**

Deletes a user-defined color or gradient with the matching *color_id*

Returns success if the color/gradient was deleted, or an error if it is not
found, is a built-in (built-ins cannot be deleted), or is followed by a light, a
scene or a preset

## /api/virtuals

Query and manage virtuals connected to LedFx

**GET**

Get configuration of all virtuals

`is_device` is the id of the device when this is a device's own virtual, else
`false`. `part_of` is the part of a device that LedFx made this virtual for,
such as a WLED segment: `{"device_id": "my_wled", "part": "segment-0"}`, with a
`part` of `null` when LedFx can't tell which one it is. It is `null` for any
other virtual.

**POST**

Adds a new virtual to LedFx based on the provided JSON configuration

## /api/virtuals/\<virtual_id\>

Query and manage a specific virtual with the matching *virtual_id* as
JSON

**GET**

Returns information about the virtual

**PUT**

Set a virtual to active or inactive. Must evaluate to True or False with
python\'s bool() (eg, true, 1, ..)

example:

``` json
{
  "active": false
}
```

**POST**

Update a virtual\'s segments configuration. Format is a list of lists in
segment order.

\[\[id, start, end, invert\], \...\]

id: valid device id start: first pixel on the device for this segment
end: last pixel on the device for this segment (inclusive) invert:
invert this segment when it is mapped onto the device

The id `"gap"` makes a gap: pixels of the effect that go to no device, such
as the empty cells of a matrix. It needs no device. Only the number of pixels
from start to end counts, and the gaps of a virtual take at most 262144 pixels
together. An id that starts with `gap-`, as clients up to 2.2.0 send it, is a
gap too, and is stored as `gap`.

example:

``` json
{
  "segments": [
      ["my_device", 0, 49, false],
      ["my_other_device", 0, 99, false],
      ["my_device", 50, 99, false]
  ]
}
```

This would end up with a virtual appearing on the devices as so:

```
[---first 50px of effect---][---last 50px of effect---] [---------------middle 100px of effect----------------]
[-------------------my_device (100px)-----------------] [---------------my_other_device (100px)---------------]
```

another example:

``` json
{
  "segments": [
      ["my_device", 0, 9, false],
      ["my_device", 20, 79, false],
      ["my_device", 90, 99, false]
  ]
}
```

This would end up with a virtual appearing on the devices as so:

```
[ 10px ]    [------ 60px of effect ------]     [ 10px ]
[-------------------my_device (100px)-----------------]
```

**DELETE**

Deletes a virtual with the matching *virtual_id*

## /api/virtuals/{virtual_id}/effects

Endpoint linking virtuals to effects with the matching *virtual_id* as
JSON

**GET**

Returns the active effect config of a virtual

**PUT**

Update the active effect config of a virtual based on the provided JSON
configuration If config given is \"RANDOMIZE\", the active effect config
will be automatically generated to random values

**POST**

Set the virtual to a new effect based on the provided JSON configuration

**DELETE**

Clear the active effect of a virtual

### Fallback effects

The effect types `multiBar`, `pitchSpectrum` and `singleColor` are called
`multi_bar`, `pitch_spectrum` and `single_color` since LedFx 3.0.0. Every
request of this API still takes the old names, and so do the websocket's event
filters and MQTT. The answers have the new ones.

/api/virtuals/{virtual_id}/effects has been extended for PUT and POST
with an optional fallback parameter

\"fallback\": (true / false / seconds)

If true ( 300 seconds ) or a value in float seconds, the current running
effect on the virtual will be set as the fallback.

Fallback is auto triggered by the completed scoll of texter2d with side
scroll or the timer expiring

This is intended for use cases such as temporarily displaying a track
name before returning to the prior effect configuration.

A virtual that the temporary effect paused, because both are on the same
pixels, runs again when it ends. One that somebody started, paused, cleared
or deleted meanwhile is left alone. Nothing comes back when another effect
replaces the temporary one, or when it is cleared.

Additionally a running temporary effect can be cancelled by triggering
the fallback via a call to /api/virtuals/{virtual_id}/fallback

This can be used for interactive scenarios such as releasing a button
that triggered the temporary effect.

## /api/virtuals/{virtual_id}/fallback

**GET**

Cancel the temporary effect on virtual_id and force the fallback to
trigger, removes any fallback timers

Use for a button release to clear the fallback effect cycle

## /api/virtuals/{virtual_id}/effects/delete

**POST**

Endpoint to remove a specific effect type from the virtual stored
configurations

``` json
{
    "type": "energy2"
}
```

The effect contained in the param provided will be removed from the
configuration for the virtual.

If that effect type is the active effect on the virtual, the active
effect will also be cleared.

If the provide effect type is not present, no change will occur, and a
success message will be returned.

## /api/virtuals/\<virtual_id\>/presets

Endpoint linking virtuals to effect presets (pre-configured effect
configs) with the matching *virtual_id* as JSON

**GET**

Get preset effect configs for active effect of a virtual. The response includes an `active` flag for each preset that returns `true` if the preset's configuration exactly matches the virtual's currently active effect configuration. This allows clients to easily identify which preset (if any) is currently being displayed on the virtual.

Example response for a virtual running the `single_color` effect with the "Blue" preset active:

``` json
{
  "status": "success",
  "virtual": "my-virtual",
  "effect": "single_color",
  "ledfx_presets": {
    "blue": {
      "name": "Blue",
      "config": {
        "color": "#0000ff",
        "brightness": 1,
        // ... additional effect config parameters
      },
      "active": true
    },
    "green": {
      "name": "Green",
      "config": {
        "color": "#00ff00",
        "brightness": 1,
        // ... additional effect config parameters
      },
      "active": false
    }
  },
  "user_presets": {
    "my-custom-color": {
      "name": "My Custom Color",
      "config": {
        "color": "#ff00ff",
        "brightness": 1,
        // ... additional effect config parameters
      },
      "active": false
    }
  }
}
```

In this example, the "Blue" preset is marked `active: true` because its configuration matches what's currently playing on the virtual. The other presets are marked `active: false`.

**PUT**

Set active effect config of virtual to a preset

``` json
{
  "category": "user_presets",
  "effect_id": "wavelength",
  "preset_id": "my_wavelength_preset"
}
```

**POST**

Save configuration of virtual\'s active effect as a custom preset for
that effect

**DELETE**

Clear effect of a virtual

## /api/virtuals_tools

Extensible support for general tools towards ALL virtuals in one call

**GET**

Lists the available tools

**POST**

Supports addition of oneshots to all virtuals. POST runs only the
`oneshot` tool. Failures are `{"status": "failed", "payload": {"type": "error", "reason": ...}}`
with these reasons:

- no `tool` in the body: `Required attribute "tool" was not provided`
- unknown tool: `Tool <tool> is not in ['force_color', 'calibration', 'highlight', 'oneshot', 'copy']`
- any other tool: `POST only runs the oneshot tool; use PUT for <tool>`

### oneshot

Fill all active virtuals with a single color in a defined envelope of timing

Intended to allow integration of instantaneous game effects over all active virtual

Repeated oneshot to a virtual will add an extra oneshot if the previous ones have not finished

- color: The color to which we wish to fill the virtual, any format supported, default is white
- ramp: The time in ms over which to ramp the color from zero to full weight over the active  effect
- hold: The time in ms to hold the color to full weight over the active effect
- fade: The time in ms to fade the color from full weight to zero over the active effect
- brightness: The brightness of the oneshot at the beginning. Defaults to 1.0 which is maximum brightness; values outside 0-1 are clamped

ramp, hold and fade must be finite numbers >= 0 (default 0), brightness a
finite number,
and color a valid LedFx color. Anything else is answered with HTTP 400 and
the standard validation error body (`status: failed`, plus an `errors`
list naming each bad field).


``` json
{
    "tool":"oneshot",
    "color":"white",
    "ramp":10,
    "hold":200,
    "fade":2000,
    "brightness":1
}
```

returns

``` json
{
    "status": "success",
    "tool": "oneshot"
}
```

**PUT**

Supports tool instances of currently only force_color and oneshot,
others may be added in the future

### force_color

Move all pixels in a virtual to specific color, will be overwritten by
active effect Use during configuration / calibration

``` json
{
  "tool": "force_color",
  "color": "blue"
}
```

``` json
{
  "tool": "force_color",
  "color": "#FFFFFF"
}
```

returns

``` json
{
    "status": "success",
    "tool": "force_color"
}
```

### oneshot

Disables all oneshots on all virtuals. Returns success if at least one oneshot is found.

``` json
{
    "tool":"oneshot"
}
```

returns

``` json
{
    "status": "success",
    "tool": "oneshot"
}
```

## /api/virtuals_tools/\<virtual_id\>

Extensible support for general tools towards a specified virtual

**GET**

Lists the available tools

**POST**

Supports addition of a oneshot to the virtual. POST runs only the
`oneshot` tool; any other tool fails with
`"POST only runs the oneshot tool; use PUT for <tool>"`. The oneshot
fields are validated as for /api/virtuals_tools.

### oneshot

Fill the specified virtual with a single color in a defined envelope of timing

Intended to allow integration of instantaneous game effects over any active virtual

Repeated oneshot to a virtual will add an extra oneshot if the previous ones have not finished

- color: The color to which we wish to fill the virtual, any format supported, default is white
- ramp: The time in ms over which to ramp the color from zero to full weight over the active effect
- hold: The time in ms to hold the color to full weight over the active effect
- fade: The time in ms to fade the color from full weight to zero over the active effect
- brightness: The brightness of the oneshot at the beginning. Defaults to 1.0 which is maximum brightness

``` json
{
    "tool":"oneshot",
    "color":"white",
    "ramp":10,
    "hold":200,
    "fade":2000,
    "brightness":1
}
```

returns

``` json
{
    "status": "success",
    "tool": "oneshot"
}
```

The virtual must be active or an error will be returned

``` json
{
    "status": "failed",
    "payload": {"type": "error", "reason": "oneshot failed"}
}
```

**PUT**

Supports tool instances of force_color, calibration, highlight, oneshot
and copy, others may be added in the future

### force_color

Move all pixels in a virtual to specific color, will be overwritten by
active effect Use during configuration / calibration

``` json
{
  "tool": "force_color",
  "color": "blue"
}
```

``` json
{
  "tool": "force_color",
  "color": "#FFFFFF"
}
```

returns

``` json
{
    "status": "success",
    "tool": "force_color"
}
```

### calibration

Force virtual into calibration mode

All segments will be switched to solid color rotation of RGBCMY on the final devices
Device backgrounds will be set to black.

Changes to virtual segments in edit virtual will be displayed on browser second tab if open on devices view and physical devices live.

Setting is not persistant. Shutting down ledfx while in calibration mode will leave virtual in normal effect settings in next cycle.

Enter calibration mode with

``` json
{
  "tool": "calibration",
  "mode": "on"
}
```

Exit calibration mode with

``` json
{
  "tool": "calibration",
  "mode": "off"
}
```

returns

``` json
{
    "status": "success",
    "tool": "calibration"
}
```

### highlight

Highlight a segment of a virtual with white, use for editing of virtual segmentations in calibration mode

Intended to highlight the last edited segment, or last reordered segment

- state: defaults to true, explicity send False to turn off highlight
- device: device id of the device which the segment is to be highlighted on, forced to lower case
- start: index of led start on device for highlight
- stop: index of led stop on device for highlight
- flip: render order inversion, default to false

``` json
{
  "tool": "highlight",
  "device": "falcon1",
  "start": 2019,
  "stop": 2451,
  "flip": true
}
```

Disable highlight

``` json
{
  "tool": "highlight",
  "state": false
}
```

returns

``` json
{
    "status": "success",
    "tool": "highlight"
}
```

### oneshot

Disables all oneshots on the specified virtual. Returns success if at least one oneshot is found.

``` json
{
    "tool":"oneshot",
    "color":"white",
    "ramp":10,
    "hold":200,
    "fade":2000,
    "brightness":1
}
```

returns

``` json
{
    "status": "success",
    "tool": "oneshot"
}
```

The virtual must be active or an error will be returned

``` json
{
    "status": "failed",
    "payload": {
        "type": "error",
        "reason": "oneshot was not found"
    }
}
```

### copy

Copy the active effect config of \<virtual_id\> to a list of other virtuals

- target: A list of virtual ids to copy the active effect config to

``` json
{
    "tool":"copy",
    "target":["my_virtual1","my_virtual2","my_virtual3"]
}
```

returns

``` json
{
    "status": "success",
    "tool": "copy"
}
```

| The virtual must have an active or an error will be returned
| target must be a list of virtual ids or an error will be returned
| At least one virtual effect copy must be successful or an error will
  be returned

## /api/effects/\<effect_id\>/presets

Endpoint for querying and managing presets (pre-configured effect
configs) for each effect with the matching *effect_id* as JSON

**GET**

Get all presets for an effect

Response includes both `ledfx_presets` (built-in, read-only) and `user_presets` (user-created, editable).

**PUT**

Rename a preset

Request body:
``` json
{
  "preset_id": "my_preset",
  "category": "user_presets",
  "name": "My Renamed Preset"
}
```

**DELETE**

Delete a preset

Request body:
``` json
{
  "preset_id": "my_preset",
  "category": "user_presets"
}
```

Note: Only `user_presets` can be renamed or deleted. Built-in
`ledfx_presets` are read-only: a PUT or DELETE with
`"category": "ledfx_presets"` fails (HTTP 200, `status: failed`) with
`"Built-in LedFx presets are read-only"`.

## /api/effects/\<effect_id\>/presets/\<preset_id\>

RESTful endpoint for deleting user presets without requiring a JSON body.

**DELETE**

Delete a user preset using path parameters only.

Example: `DELETE /api/effects/energy/presets/my_custom_preset`

This endpoint only supports deleting from `user_presets`. Built-in `ledfx_presets` cannot be deleted.

Success response:
``` json
{
  "status": "success"
}
```

Error responses (all return HTTP 200):
```
{
  "status": "failed",
  "payload": {
    "type": "error",
    "reason": "Effect energy does not exist" |
              "Effect energy has no user presets" |
              "Preset my_preset does not exist for effect energy in user presets"
  }
}
```

## /api/scenes

See [Scenes API Documentation](scenes.md) for complete details.

## /api/venues

See [Venues API Documentation](venues.md) for complete details.

## /api/integrations

Endpoint for managing integrations. Integrations are written to allow
ledfx to communicate with other software, and vice versa.

**GET**

Get info of all integrations Optional, send request body to get specific
info of integrations Any of: \[\"id\", \"type\", \"active\", \"status\",
\"data\", \"config\"\]

example:

``` json
{
  "info":"status"
}
```

STATUS REFERENCE 0: disconnected 1: connected 2: disconnecting 3:
connecting

**PUT**

Toggle an integration on or off

example:

``` json
{
  "id": "myqlc"
}
```

**POST**

Create a new integration, or update an existing one (send its `id`). An
update restarts the integration with the new config; one that was active
is reconnected and stays active, one that was off stays off. A setting that you
leave out goes back to its default, except `tls` and `ca_certificate` of an MQTT
integration, which keep their values.

``` json
{
  "type": "qlc",
  "config": {
      "description": "QLC Test",
      "ip_address": "127.0.0.1",
      "name": "myQLC+",
      "port": 9999
      }
}
```

``` json
{
  "type": "spotify",
  "config": {
      "description": "Spotify triggers for party",
      "name": "Party Spotify"
      }
}
```

**DELETE**

Delete an integration, erasing all its configuration and data.

``` json
{
  "id": "myqlc"
}
```

NOTE: This does not turn off the integration, it deletes it entirely!
(though it will first turn off..)

## /api/integrations/qlc/\<integration_id\>

Endpoint for querying and managing a QLC integration. LedFx needs QLC+ 5.2
or newer, with its web access switched on and without a login.

**GET**

Returns info from the QLC+ integration.

Specify \"info\", one of:
`["event_types", "qlc_widgets", "qlc_listeners"]`

*event_types*: retrieves a list of all the types of events and
associated filters a qlc listener can subscribe to. For a scene it lists
the scenes' names

*qlc_widgets*: retrieves a list of all the widgets that can be modified,
formatted as \[(ID, Type, Name),\...\] for \"type\":

-   \"Buttons\" are pressed (255) or let go (0). A button that QLC+ shows
    only while it is held (\"flash\") needs both. Every other button acts on
    either value, so 0 switches a toggle button once more
-   \"Audio Triggers\" are either off (0) or on (255)
-   \"Sliders\" can be anywhere between 0 and 255

*qlc_listeners*: retrieves a list of all of the events that QLC is
listening to, and their associated widget value payloads

``` json
{
  "info": "qlc_listeners"
}
```

In the requests below, `scene_id` in an `event_filter` takes the scene's id
or its name. LedFx stores the id, so the listener stays with the scene when
it is renamed. `effect_name` takes the effect's name, as `event_types` lists it.
LedFx stores the effect's type, so the listener still works after an update that
renames the effect.

**PUT**

Toggle a QLC+ event listener on or off, so that it will or will not send
its payload to set QLC+ widgets

``` json
{
  "event_type": "scene_activated",
  "event_filter": {
      "scene_id": "scn_5h2k9w7qxc"
      }
}
```

**POST**

Add a new QLC event listener and QLC+ payload or update an existing one
if it exists with same event_type and event_filter The \"qlc_payload\"
is a dict of {\"widget_id\": value} that will be sent to QLC+

``` json
{
  "event_type": "scene_activated",
  "event_filter": {
      "scene_id": "scn_5h2k9w7qxc"
      },
  "qlc_payload": {
      "0":255,
      "1":255,
      "2":169
      }
}
```

**DELETE**

Delete a QLC event listener, and associated payload data.

``` json
{
  "event_type": "scene_activated",
  "event_filter": {
      "scene_id": "scn_5h2k9w7qxc"
      }
}
```

NOTE: This does not turn off the integration, it deletes it entirely!
(though it will first turn off..)

## /api/integrations/dmx_input/\<integration_id\>

The channel mappings of a DMX Input integration. See
[Control LedFx from SoundSwitch](../howto/soundswitch_dmx.md) for what they do.

**GET**

Returns the mappings, the latest DMX of each universe, and the venues and
virtuals to choose from

``` json
{
  "mappings": [
    {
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
      "type": "color",
      "channels": [2, 3, 4],
      "virtual_id": "vrt_8c4t0r2jhm"
    },
    {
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

Channels count from 1; 0 is no channel. Universes count from 0. A `color` or
`fixture` mapping has a `virtual_id` or a `venue_id`. `"active": false`
switches a mapping off. Other keys are kept as they are. LedFx gives each
mapping an `id`, by which API v2 names it; it stays when the mapping is
replaced, and an `id` that you send is not taken.

**POST**

Adds a mapping: `{"mapping": {...}}`. With an `index` (from 0), it replaces
the mapping at that place: `{"mapping": {...}, "index": 2}`

**DELETE**

Deletes the mapping at `{"index": 2}`

## /api/integrations/dmx_input/\<integration_id\>/pause

**PUT**

`{"paused": true}` mutes every mapping: the lights go back to their effects at
once, and LedFx keeps listening. `false` ends it. To mute the DMX input for one
venue or one virtual, use `PUT /api/venues/<venue_id>/pause` or
`PUT /api/virtuals/<virtual_id>/dmx_pause` with the same body. All three are
kept when LedFx restarts. `GET /api/virtuals` says `dmx_mapped` and
`dmx_paused` for each virtual.

## /api/integrations/spotify/\<integration_id\>

Endpoint for querying and managing a Spotify integration.

**GET**

Get all the song triggers

**PUT**

Move an existing song trigger to another scene. Takes the same body as
POST; the trigger is the one for that `song_id` and `song_position`, and it
is reassigned to `scene_id` (with `song_name` updated). Fails with
`"Trigger <song_id>-<song_position> does not exist"`, `"Scene <id> does
not exist"`, or the missing-attributes reason, and changes nothing.

**POST**

Create a new song trigger. A song position triggers one scene: if another
scene already has a trigger for that `song_id` and `song_position`, POST
fails with `"Trigger <id> already belongs to scene <scene>; use PUT to move
it"` and changes nothing.

``` json
{
  "scene_id": "my_scene",
  "song_id": "347956287364597",
  "song_name": "Really Cool Song",
  "song_position": 43764
}
```

**DELETE**

Delete a song trigger. The trigger id is `<song_id>-<song_position>`.

``` json
{
  "trigger_id": "347956287364597-43764"
}
```
