# API v2 reference

LedFx serves a typed REST API under `/api/v2`, next to the v1 API described
in the other pages of this section.

- A running LedFx serves the contract, an OpenAPI 3.2 document, at
  `/api/v2/openapi.json`, and this reference at `/api/v2/docs` (for example
  <http://localhost:8888/api/v2/docs>).
- The repository keeps the same document at `openapi/ledfx-v2.json`, and the
  reference below renders that copy. Its `info.version` is the contract
  version, not the LedFx release. It stays 2.0.0 until LedFx 3.0.0 is released,
  additions included. After that it changes only when the API does (minor for
  additions, major for a break).
- Requests are strict, and responses may gain fields: ignore response fields
  you do not know.
- **A list of values in a response may grow too,** such as the states of a job, the kinds
  of an audio input or the reasons why a light is off. Treat a value that you don't know
  as "something else", and don't fail. A client whose types are generated often
  refuses such a value, so look for the option of your generator that takes it.
- The settings in a `config` belong to the type of the effect, the device or the
  integration, and not to the API. A release can add, rename or remove some, or change
  their limits. What is stored is carried over. `GET /schemas` says which settings the
  running LedFx has, so read them there rather than building them into a client.
- In a client made with openapi-typescript, take the type of an answer from the
  answer: `Virtual["config"]` has every setting, while
  `components["schemas"]["VirtualConfig"]` is what a request may send, so every
  setting that has a default is optional there. `name` has none.
- Errors are RFC 9457 problems (`application/problem+json`) with a stable
  `type` such as `urn:ledfx:problem:not-found`. A 409 for something that is in
  use, such as a name or an address, says what uses it in `in_use_by`:
  `{"kind": "device", "id": "dev_0c3r8t5hzn"}`. A preset's id is one of the effect type
  in the path, or for `save-preset` of the type that the virtual runs. When a
  preset uses a color or a gradient, that entry's `GET …/usage` has its type.

## Texts for people

Problems, troubles and other reasons have a sentence for people, in `detail`, `msg`
or `reason`.

- It is in English unless you ask for another language. Its wording can change in any
  release, so show it, and never compare it or take values out of it.
- For a program, `type` of a problem and of each entry in `errors` says what is wrong,
  and `code` of a trouble what kind it is. These stay the same. A later release can
  add new ones, so treat one that you don't know as an error in general.
- Beside the sentence, `message` says which one it is, and has the values in it:
  `{"key": "light_not_found", "params": {"id": "vrt_7k2m9x4qwe"}}`. A client in another
  language looks the key up in its own texts. A key always means the same sentence,
  and a later release can add keys. Where `message` is null or missing, or its key is
  one that you don't know, show the English.
- An entry in `errors` has the values in `params`, such as the limit:
  `{"type": "less_than_equal", "params": {"le": 10}}`. If LedFx itself refused the
  value, its `type` is the key of the sentence.
- What people wrote, such as the names of lights and scenes or the label of a dial, is
  never translated, and neither is what an extension says.
- `GET /translations` lists the languages that LedFx has: so far that is English alone.
  `GET /translations/{language}` has the sentences of one by their keys, also by the
  `type` of an entry in `errors`. Put the `params` in the place of their names in braces.
  Where a sentence depends on a number, it is
  `{"value": "count", "forms": {"one": "…", "other": "…"}}`: take the form by the plural
  category of that value, as `Intl.PluralRules` gives it, or else `other`. The built-in
  colors are there too, `red` as `color_name_red`. What isn't translated is missing.
- `GET /schemas`, `/effect-node-types` and `/effect-recipes` take a `?language=`, such as
  `de`, for their texts. A text without a translation is in English, and
  all of them are if LedFx doesn't have the language. `de-AT` gets `de`, and `pt`
  gets `pt-BR` if that is the only Portuguese. The header
  `Content-Language` says which one came. An effect's `category` is always in
  English, to group by, and `category_name` is the text to show for it.

## Using v2

Every v2 path starts with `/api/v2`. LedFx makes the id of what it stores: a
kind and ten random characters, such as `vrt_7k2m9x4qwe` for a virtual or
`dev_0c3r8t5hzn` for a device. An id never changes and says nothing about the
name. Take an id as LedFx gives it, and don't build one yourself.

Some have a form of their own: a built-in effect or preset has a word, such as
`rainbow` or `reset`, a Sendspin or Snapcast server an id made from its first name,
and a job a UUID. In a path, an id of another form is a 422. For an effect, a preset,
a color, a gradient, a Sendspin or Snapcast server and the `key` of a found device it
is a 404, as for one that names nothing.

Request bodies are JSON and are checked strictly: unknown keys, wrong types
(`"0.5"` for a number) and out-of-range values are refused with a 422 problem whose `errors` name each
field by its place in what you sent, for example `["body", "config", "max_brightness"]` or
`["body", "virtuals", 0, "effect"]`. While a `PATCH` has unknown
keys, `errors` names only those. A body that is not JSON is a 400, another
`Content-Type` than `application/json` a 415, and more than 5 MB a 413.

The same holds for what comes after the `?` of an address: a parameter that the route doesn't
have is a 422 at `["query", "include_secret"]`. An action that takes no body refuses one with
keys in it. An empty one and `{}` are fine.

A web page of an origin that LedFx doesn't allow gets a 403
(`urn:ledfx:problem:forbidden`). The setting `allowed_origins` adds one.

A name has at most 128 characters. LedFx stores it without the spaces around it,
and refuses one with a control character, such as a line break, with a 422. So it
does with one that shows nothing: empty, or only spaces and invisible characters.
Only in a DMX mapping, which needs no name, such a one becomes `null`.

Virtuals:

| Method and path | What it does |
|---|---|
| `GET /virtuals`, `GET /virtuals/{virtual_id}` | List virtuals, or read one: settings, segments, state, the running effect, and the preset it matches (`matching_preset_id`, and `matching_part_preset_ids` for each effect that it runs itself) |
| `POST /virtuals` | Create a virtual (`{"config": {"name": "Küche"}}`); LedFx makes the id (`vrt_7k2m9x4qwe`), which is in the `Location` header |
| `PATCH /virtuals/{virtual_id}` | Change only what you send: `config` settings, `segments`, `active`, `dmx_paused` |
| `POST /virtuals/{virtual_id}/duplicate` | Make a copy, off, under a new name (`{"name": "Shelf 2"}`) |
| `GET /virtuals/{virtual_id}/removal` | What deleting the virtual would delete and change |
| `DELETE /virtuals/{virtual_id}` | Delete a virtual |
| `GET`, `PUT`, `PATCH`, `DELETE /virtuals/{virtual_id}/effect` | Read, start (`{"type": "rainbow", "config": {…}}`), adjust (`{"config": {"speed": 2}}`; with `"type": "rainbow"` a 409 if another effect runs) or clear the effect |
| `GET`, `PUT`, `PATCH`, `DELETE /virtuals/{virtual_id}/effect/parts/{part}` | The same for an effect that the running one runs itself, such as the `mask` of a Blender |
| `POST /virtuals/{virtual_id}/effect/randomize`, `…/effect/reset` | Random or default settings for the running effect |
| `GET /virtuals/{virtual_id}/effect-history`, `DELETE …/effect-history/{effect_id}` | The effects this virtual remembers settings for |
| `POST /virtuals/{virtual_id}/restore-effect` | Return now to the effect a timed effect replaced, and to the virtuals it paused |
| `POST /virtuals/clear-effects`, `/virtuals/apply-config`, `/virtuals/set-effect` | Act on many virtuals (default: all) |
| `POST /flashes` | Flash virtuals with a color (default: all): `{"color": "red", "hold_ms": 2000, "fade_ms": 300, "virtual_ids": null}`. The answer has its `id`, the virtuals that took it, and when it ends |
| `PATCH /flashes/{flash_id}` | Hold a flash for `hold_ms` from now; with 0 it fades out from where it is |
| `DELETE /flashes/{flash_id}`, `DELETE /flashes` | End a flash, or all of them, at once |
| `POST /virtuals/force-color`, `/virtuals/{virtual_id}/force-color` | Show one color |
| `PUT`/`DELETE /virtuals/{virtual_id}/calibration`, `PUT`/`DELETE …/highlight`, `POST …/copy-effect` | Calibration tools, and copying an effect to other virtuals |

For a flash that lasts while a finger is on a button, ask for two seconds
(`"hold_ms": 2000`) and renew it each second with the `PATCH`. Then no light stays on
when a phone loses its Wi-Fi. Of several flashes on a virtual the latest shows, and the
one before comes back if it still runs. Changing or ending one leaves the others alone.

Devices:

| Method and path | What it does |
|---|---|
| `GET /devices`, `GET /devices/{device_id}` | List devices, or read one: settings, address, MAC address, whether it is online and why not, whether it answered, its virtuals |
| `POST /devices` | Add a device (`{"type": "wled", "config": {"ip_address": "192.0.2.7"}}`) and a virtual for its pixels, whose id is `own_virtual_id` |
| `PATCH /devices/{device_id}` | Change only the settings you send |
| `GET /devices/{device_id}/removal` | What deleting the device would delete and change |
| `DELETE /devices/{device_id}` | Delete a device and the virtuals it leaves without pixels |
| `POST /devices/{device_id}/activate` | Open the connection to a device, without waiting for it |
| `POST /devices/{device_id}/ping` | Ping a device four times |
| `PUT`, `DELETE /devices/{device_id}/test-pattern` | Light pixels of a device to find out where they are (`{"parts": [{"start": 0, "end": 4, "color": "red"}], "duration_s": 60}`), or end that |

Hubs, the bridges and servers that devices are behind:

| Method and path | What it does |
|---|---|
| `GET /hubs`, `GET /hubs/{hub_id}` | List them, or read one: a Philips Hue bridge or an OpenRGB server, its address, whether it is online and why not, and its devices |
| `GET /hubs/{hub_id}/available-devices` | List what is behind it now: the entertainment areas of a Hue bridge, or the devices of an OpenRGB server, each with the device that LedFx has for it |
| `POST /hubs` | Add an OpenRGB server (`{"type": "openrgb", "address": "192.0.2.20"}`), also one that doesn't answer |
| `PATCH /hubs/{hub_id}` | Change its name, address or port, for all of its devices |
| `POST /pairing` | Pair with a Hue bridge (`{"type": "hue", "address": "192.0.2.4"}`) or a Nanoleaf; answers 202 with a job |
| `POST /hubs/{hub_id}/pairing` | Pair with the bridge at a hub's address again; the same kind of job |
| `GET /hubs/{hub_id}/removal` | What deleting it with its devices would take with it, as for a device; it changes nothing |
| `DELETE /hubs/{hub_id}` | Remove it, and its login. With `with_devices=true` its devices go too; without, a hub with devices is a 409 |

- LedFx asks each hub once a minute whether it is there. `online` false with
  `trouble` null means that it is still connecting.
- No answer has the login of a bridge. `needs_pairing` is true when the bridge
  doesn't know LedFx, or no longer.
- LedFx uses a login only with the bridge that made it. When another one answers at a
  hub's address, or the bridge was reset, `needs_pairing` is true. Pairing again with
  `POST /hubs/{hub_id}/pairing` keeps the hub and its devices.
- A Hue bridge moves to a new address only when LedFx finds the same bridge there.
  Another one is a 409 (`urn:ledfx:problem:needs-pairing`), and gets no login.
- While a pairing waits for somebody to press the button, the job's `progress` says
  what to do (`what_to_do`), for a minute at most. Then its `result` has the
  `hub_id` of the bridge, or the `device_id` of the Nanoleaf, which the job adds.
  One that LedFx had keeps its id, and all of its devices get the new login.
- To add a device behind a hub, send the `add` of its entry in
  `GET /hubs/{hub_id}/available-devices` to `POST /devices`. It has the `hub_id`, which each
  device then shows; a device that LedFx reaches by itself has null there.
  `add` is null for an entertainment area whose name another one has already;
  `cannot_add` says what to do, in words to show.
- OpenRGB numbers its devices anew when one comes or goes. LedFx finds each by its
  name, serial number and place, and then changes the `openrgb_id` in its `config`.
  Who changes the `openrgb_id` chooses another device. The `key` of an entry in
  `/available-devices` stays with its device.
- While LedFx can't use a hub, its devices are offline, and their `trouble` has the
  code `hub`. The hub's own `trouble` says why, once for all of them.
- A hub stays when its last device is deleted.

Color pads. A pad set has a grid of them, and the virtuals that they all recolor (a
venue in v1):

| Method and path | What it does |
|---|---|
| `GET /pad-sets`, `GET /pad-sets/{pad_set_id}` | List the sets of pads, or read one: its virtuals, its color pads, which pad is on (`active_pad_index`), and which virtuals don't show it (`pad_not_shown_on`) |
| `POST /pad-sets` | Create a set of pads (`{"name": "Main Stage", "rows": 2, "columns": 4}`) with a rainbow on them, and with the virtuals in `virtual_ids`. A name another set has is a 409, also in a `PATCH` |
| `PATCH /pad-sets/{pad_set_id}` | Change only what you send: `name`, `virtual_ids` (the whole list; with `"move": true` also those in another set), `grid` (`pads` has one pad for each cell; `rows` or `columns` without it keep the pads that still fit), `changed_pads` (only some pads: `[{"pad_index": 3, "color": "#ff0000"}]`, so that two people who change different pads don't undo each other), `dmx_paused` |
| `DELETE /pad-sets/{pad_set_id}` | Delete a set of pads; its virtuals stay |
| `PUT`, `DELETE /pad-sets/{pad_set_id}/active-pad` | Press a pad (`{"pad_index": 0}`), or release the one that is on. A virtual without an effect shows the plain color meanwhile; one that is switched off, or whose pixels another one has, is in `pad_not_shown_on` with the `reason` |

Presets:

| Method and path | What it does |
|---|---|
| `GET /effects/{effect_id}/presets`, `GET …/presets/{preset_id}` | List the presets of an effect type, or read one: the built-in ones (`"builtin": true`), then the user's |
| `POST /effects/{effect_id}/presets` | Create a preset (`{"name": "Slow", "config": {"speed": 0.5}}`) |
| `PATCH …/presets/{preset_id}` | Change only what you send of a preset of the user's: `name` (`{"name": "Calm"}`), `config` settings, all `parts`. Its id stays |
| `DELETE …/presets/{preset_id}` | Delete a preset of the user's |
| `GET /virtuals/{virtual_id}/presets` | List the presets of the effect a virtual runs, each with `active`. With `?part=mask` those of that part of it |
| `POST /virtuals/{virtual_id}/apply-preset` | Start an effect with a preset's settings (`{"type": "rainbow", "preset_id": "cascade"}`), also as a `part` of the running one |
| `POST /virtuals/{virtual_id}/save-preset` | Save the settings of the running effect, or of a `part` of it, under a name (`{"name": "Slow"}`), or update the user's preset of that name. With `"type": "rainbow"` only if that effect runs |

Scenes:

| Method and path | What it does |
|---|---|
| `GET /scenes`, `GET /scenes/{scene_id}` | List the scenes, or read one: what each of its virtuals gets, and whether it is `active` |
| `POST /scenes` | Create a scene from what the virtuals run now (`{"name": "Party"}`; `virtual_ids` for some of them), or from `virtuals` |
| `PATCH /scenes/{scene_id}` | Change only what you send: `name`, `image` (a picture's `src`, as `GET /assets` has it, or `null`; an icon that the page of LedFx 2 gave the scene is `null` too, and stays until you send a picture), `tags` (the whole list, such as `["calm", "evening"]`; a tag has no comma in it), `virtuals` |
| `GET /scenes/{scene_id}/removal` | What deleting the scene would delete and change |
| `DELETE /scenes/{scene_id}` | Delete a scene, and what refers to it |
| `POST /scenes/{scene_id}/snapshot` | Give a scene what its virtuals run now, or those of `virtual_ids`. With `name` it is renamed in the same step |
| `POST /scenes/{scene_id}/activate` | Give the virtuals what the scene has for them; `not_set` names those that could not be set, and why, and `switched_off` the lights that made room |
| `POST /scenes/{scene_id}/deactivate` | Clear the effects of the virtuals that the scene sets |
| `GET`, `POST /song-moments` | List the moments of songs at which a scene starts, or make one of the song that plays (`{"scene_id": "scn_5h2k9w7qxc", "title": "…", "artist": "…", "duration_ms": 213000, "position_ms": 43764, "song_id": "…"}`, as `GET /now-playing` has them; `song_id` can be missing) |
| `PATCH`, `DELETE /song-moments/{song_moment_id}` | Start another scene there (`{"scene_id": "…"}`), or delete the moment |

Colors and gradients:

| Method and path | What it does |
|---|---|
| `GET`, `POST /colors` | List the colors, built-in ones first, or save one (`{"name": "Dusk", "value": "#4b0082"}`) |
| `GET`, `PATCH`, `DELETE /colors/{color_id}` | Read a color, change its name or value, or delete it |
| `GET /colors/{color_id}/usage` | What uses a color: the ids of the virtuals and scenes, and the presets |
| `GET`, `POST /gradients`, `GET`, `PATCH`, `DELETE /gradients/{gradient_id}`, and `GET /gradients/{gradient_id}/usage` | The same for gradients |

An entry is `{"id", "name", "value", "builtin"}`. A built-in one can't be changed
or deleted (409), and neither can one be deleted that a light, a scene, a preset
or a saved effect uses. The answer says what uses it, and so does `GET …/usage`
before anything changes: `{"virtual_ids", "scene_ids", "presets",
"effect_ids", "playlist_ids"}`, each preset as `{"effect_id", "preset_id", "name"}`.
`effect_ids` has the saved effects that draw with it. `playlist_ids` is only for
pictures, and empty here.

A setting of an effect that holds a color or a gradient takes a value (`#ff8800`,
`linear-gradient(90deg, …)`) or the id of a saved or built-in one
(`"gradient": "grd_7k2m9q4xwz"`). With an id the light follows the entry: when
that changes, the light changes too. Reads answer what is stored, so an id stays
an id. An id that names nothing is a 422. The name of a built-in gradient is
stored as its id.

Playlists:

| Method and path | What it does |
|---|---|
| `GET /playlists`, `GET /playlists/{playlist_id}` | List playlists, or read one: its scenes with their times, or `"every_scene": true` |
| `POST /playlists` | Create a playlist (`{"name": "Evening", "items": [{"scene_id": "scn_5h2k9w7qxc", "duration_ms": 60000}]}`), or one of every scene (`{"name": "All", "every_scene": true}`) |
| `PATCH /playlists/{playlist_id}` | Change only what you send, also in `timing`; `items` is the whole list. A playlist that is playing goes on with the change at once |
| `DELETE /playlists/{playlist_id}` | Delete a playlist, and stop it if it is playing; its scenes stay |
| `POST /playlists/{playlist_id}/start` | Start a playlist. `{"mode": "shuffle"}` or a `timing` holds until it stops, or until that setting of the playlist is changed |
| `GET /playlist-player` | What plays now: the playlist, the scenes in the order of this round, where it is and the time left |
| `PATCH /playlist-player` | Pause, or go on: `{"paused": true}` |
| `POST /playlist-player/stop`, `…/next`, `…/previous` | Stop, or go to the next or the previous scene |

- A new playlist without `items` is one of every scene. An empty `items` list is a
  422. In a `PATCH`, `{"every_scene": true}` drops the items, and `{"items": […]}`
  makes it a list again.
- `missing_scene_ids` names the scenes in `items` that don't exist. When you
  delete a scene, playlists lose it, and one left with no scene is deleted.
- A new playlist gives each scene 30 seconds, unless you send
  `default_duration_ms` or the item has a `duration_ms`.
- A time in a request is from half a second to a week, also in `items` you read and
  send back. A longer one from v1 is shown, and stays as long as you don't send it.
- Starting a playlist with no scene to play is a 409, and so is pausing or
  skipping when nothing plays.

Effects, and how people build their own:

| Method and path | What it does |
|---|---|
| `GET`, `POST /effects` | List the effects: the built-in ones (`"builtin": true`), then those that people saved. Or save one (`{"name": "My bass wave", "definition": {…}}`) |
| `GET`, `PUT`, `DELETE /effects/{effect_id}` | Read an effect, change it, or delete it with its presets. A built-in one has no `definition`, and changing or deleting it is a 409 |
| `GET /effects/{effect_id}/usage` | What uses an effect, as for a color |
| `POST /effects/validate` | Check a definition without saving it |
| `GET /effect-node-types` | What a definition can be made of: the types of node with their settings and defaults, and what a setting can follow in the sound |
| `GET /effect-recipes` | Ready-made definitions to start from. Save a copy to use one |
| `GET`, `POST /effect-drafts` | List the effects that are being made, or start one, on a light: `{"definition": {…}, "virtual_id": "vrt_7k2m9x4qwe"}`, or without one: `{"definition": {…}, "shape": {"pixel_count": 256, "rows": 16}}` |
| `GET`, `PATCH`, `DELETE /effect-drafts/{draft_id}` | Read a draft and how it runs, change or renew it, or end it. `virtual_id` shows it on another light, or on none (`null`) |
| `POST /effect-drafts/{draft_id}/save` | Save a draft as a new effect (`{"name": "My bass wave"}`) or in place of a saved one (`{"effect_id": "eff_8k3q2m9xwz"}`), and end it |

- **A saved effect is an effect type.** Its id (`eff_8k3q2m9xwz`) works wherever a
  type does: on a virtual, in a scene and for presets. Its dials are its
  settings, and `GET /schemas/effect` lists it after the built-in ones.
- **A layer can show an effect that comes with LedFx:** a node of the type `effect`, with
  `"params": {"effect": {"type": "smoke2d", "config": {"speed": 1}}}`. It can be the
  `image` or the `mask` of a layer. As a mask, its brightness counts. Each effect with
  `usable_as_layer` in `GET /schemas/effect` can be one. That leaves out the Blender,
  Radial and the effects that people made. Settings that are left out have their defaults.
  A dial of one of its settings names it in `setting`: `{"id": "bright", "node": "a",
  "param": "effect", "setting": "brightness"}`. One in `hidden` of `GET /schemas/effect`
  can't be a dial (422).
- **A change shows at once** on every light and in every scene that uses it, and
  what moves goes on moving. A dial that nobody turned takes its new default.
- **A dial's id holds its value.** Under another label the value stays. If a dial
  is gone, or a value is outside its new range, `PUT` mends the stored settings of
  virtuals, scenes and presets in the same step: `"adjusted": [{"kind": "scene",
  "id": "scn_5h2k9w7qxc"}]`.
- **One that a virtual or a scene uses can't be deleted** (409). The answer says
  which.
- **A 422 names everything that is wrong** with a definition, each with its place:
  `["body", "definition", "nodes", 2, "params", "speed"]`. In a formula, the last
  part is the character, counted from 0.
- **`"available": false`** means that no light can run it, as when a newer LedFx
  made it. `problems` says why.
- **A draft shows in place of the light's effect,** which goes on when the draft
  leaves. Everybody else sees the light as before; only `draft` on the virtual says
  that there is one. Nothing of a draft is stored.
- **A draft ends** `duration_s` seconds after the last `PATCH` that was accepted (5
  to 300, and 60 unless you say so), so none stays when its client is gone. `PATCH`
  with `{}` only renews it. A refused `PATCH` changes nothing, and so doesn't renew it
  either. There can be 8 drafts at a time: one more is a 409.
- **Who operates the light gets it:** the draft leaves, and `light_lost` says why.
  A light that is switched off stays dark (`"off"`): switch it on first. Then
  `PATCH` with that light as `virtual_id` shows the draft there again.
- **When a draft takes too long,** LedFx draws it at half the size, or only every second
  frame (`slowed`), and `slowest_node` is the node that takes the most time. One that is
  still too slow is refused, or leaves the light. On a light, nodes of the type `effect`
  only ever slow a draft down: they don't count for that. On no light they do: a draft
  whose frames each take LedFx 0.1 seconds of work is no longer drawn there.
- **A draft needs no light.** `subscribe_draft_preview` shows it on the websocket,
  from its start to its end, wherever it moves. `shape` says what it is drawn on: that
  of its light, as it hangs on the wall, and after that the same, so the preview goes
  on when somebody else gets the light. Send a `shape` for a draft that starts
  without a light, or to see it in another one; it counts while the draft is on no
  light. With `null` it keeps the one that it has. A shape is tried out whenever you send
  it, and refused if it takes too long to draw (422). A definition that only the light can
  draw in time is taken: after that light the draft isn't drawn, and `problem` says why,
  until a change that fits. On no light, a draft is drawn only while somebody watches, at
  most 60 times a second.
- **A definition that fails while it is drawn** gives way to the one before:
  `running_revision` is lower than `revision`, and `problem` says why. If there is
  none before, or it takes too long, the light shows its own effect again. One that
  had worked for a while first starts afresh: when that works, `problem` is set, and
  `running_revision` stays the same. A node of the type `effect` that fails is black, and
  the rest is drawn: then too `problem` is set, and `running_revision` stays the same.
- **While no music plays,** `"sound": "test"` lets a draft hear a made-up beat of 120
  a minute, with every source that a setting can follow. Nodes of the type `effect` hear
  it too. Every other light, and the
  saved effect after a save, hears the real sound (`"live"`).
- **After saving,** the light runs the saved effect from where the draft was. If it
  has its own settings for that effect, it uses them: with a brightness of 0.2, it
  is darker than the draft was.
- **While a draft shows,** an effect with `restore_after_s` is refused (409, "is being
  streamed to") on the light of a whole device that the draft's light uses, as it is
  while an effect runs there. A draft on such a light is refused in the same way.

LedFx's own settings:

| Method and path | What it does |
|---|---|
| `GET /config` | Read the settings, or with `?key=audio&key=port` only those |
| `PATCH /config` | Change only what you send: `{"audio": {"min_volume": 0.3}}` keeps the rest of `audio`. What LedFx does in silence is replaced as a whole: `{"silence_scene": {"action": {"type": "scene", "scene_id": "scn_5h2k9w7qxc"}}}`, `{"type": "dark"}`, or `{"type": "let_go"}`, which stops sending to the lights |
| `GET /config/export` | The whole config as a file, without passwords, tokens and keys; `?include_secrets=true` puts them in |
| `POST /config/import` | Replace the whole config with an exported file, and restart LedFx. A file that is not a LedFx config is a 422, and nothing changes |
| `POST /config/reset` | Back to the defaults, without devices, virtuals or scenes, and restart LedFx |

A client that stores something about a LedFx knows it again by the `id` in `GET /system`, also
at another address:

- It stays the same after a restart, an update and `POST /config/reset`. In safe mode it is
  `null`: LedFx doesn't know its config then, so keep the id that you have. After a
  reset out of safe mode it can be another one, as the old one is only in the broken file.
- `POST /config/import` takes the id in the file. After a move to another computer, clients
  find the same LedFx there. A file without an id leaves LedFx its own.
- Two computers that were set up from one export therefore have the same id, and a client
  takes them for one LedFx. The API can't give LedFx a new id. By hand it works: stop one
  of them, take the line `instance_id` out of its `config.json`, and start it again.
- It proves nothing. Whoever reaches LedFx can read it, and the exported file has it.

Pictures:

| Method and path | What it does |
|---|---|
| `GET /assets` | List the user's pictures and the built-in ones, or with `?source=user` or `?source=builtin` only those |
| `GET /assets/accepted-types` | The file types and the size that an upload may have |
| `POST /assets` | Store a picture: a form (`multipart/form-data`) with the parts `path` (`icons/led.png`) and `file`, up to 10 MB. When the path is taken it gets a free one, such as `icons/led (2).png`: use the `src` of the answer. The part `overwrite=true` replaces the picture instead |
| `DELETE /assets?path=` | Delete a picture of the user's, also one that is used. Effects keep its path in their settings, and show their default picture when they start again |
| `GET /assets/usage?path=` | What uses a picture of the user's, as for a color, and the playlists that have it as their image |
| `GET /images/content?src=` | The picture as it is stored. When a picture changes under the same `src`, as a cover does, put a `version` of your own beside it, here and for a thumbnail: LedFx ignores it, and a browser asks again |
| `GET /images/thumbnail?src=` | A small copy, `size_px` (128) at its longer side; `dimension` and `animated` change that |
| `GET /images/frames?src=` | The frames of an animated picture as JPEGs in base64, at most `max_frames`, made smaller than `size_px` (128) |
| `GET /images/gradients?src=` | Gradients made of the picture's colors |
| `GET /image-cache` | What LedFx keeps of pictures from the web, and of thumbnails |
| `DELETE /image-cache` | Empty the cache, or with `?url=` drop one picture and its thumbnails |
| `POST /image-cache/refresh` | Download a picture, for the first time or again (`{"url": "https://…"}`) |

A `src` is a path in the user's assets (`icons/led.png`), a built-in picture
(`builtin://flame.webp`) or an http(s) URL. Listed pictures have one, and the
effect settings for pictures take the same. The cover of the track that plays is
not in the list: `GET /now-playing` has its `src`. A listed picture also has a
`name` for people, such as `Flame`.

Looking at a picture downloads nothing. LedFx fetches a URL when an effect shows it,
or when you ask with `POST /image-cache/refresh`, and keeps the picture. Until then
`GET /images/…` answers 404 for it. It fetches from the internet only: to refresh from
an address in the home network, or from a name that can't be looked up, is a 422. LedFx
answers 503 when a download, or making what was asked for, takes longer than 10 seconds.

Discovery and jobs:

| Method and path | What it does |
|---|---|
| `GET /found-devices` | What LedFx found on the network by itself and doesn't use yet, and whether it looks. The websocket tells of each change |
| `PATCH /found-devices/{key}` | Don't offer one any more, or bring it back: `{"ignored": true}` |
| `POST /discovery/wled` | Start a search for WLEDs; answers 202 with a job |
| `POST /discovery/lifx` | The same for LIFX devices |
| `POST /discovery/launchpad` | The same for a Launchpad attached to LedFx's machine |
| `POST /discovery/sendspin` | Start a search for Sendspin servers |
| `POST /discovery/mqtt` | Start a search for MQTT brokers and Home Assistant |
| `POST /discovery/music-assistant` | Start a search for Music Assistant servers |
| `POST /audio/devices/refresh` | Look for the sound inputs of LedFx's machine again, for one that LedFx didn't notice by itself. Its job has no result: read `GET /audio/devices` when it has ended |
| `GET /jobs/{job_id}` | Read a job: its status, and what it has found so far. The websocket tells of each change |
| `POST /jobs/{job_id}/cancel` | End a job early; it keeps what it had found |

LedFx itself:

| Method and path | What it does |
|---|---|
| `GET /system` | Which LedFx this is (`id`), the version and build, the Python version, the platform and whether LedFx runs as an app or in a container (for a report), the address, what this LedFx can do, why it is in safe mode, whether the lights are off (`lights_off`) or the sending to them is paused (`sending_paused`), what the silence scene is doing, and whether the silence let go of the lights (`lights_let_go`) |
| `PATCH /system` | Turn the lights off or on: `{"lights_off": true}`. Pause the sending to them, or go on: `{"sending_paused": true}`. LedFx saves neither |
| `GET /system/migration-report` | What the last update of LedFx changed in the config: new ids by old id, new names, and references it removed or kept, each with a code, the kind of thing that is missing, and the current id and name of the thing that has it. `null` when it changed nothing |
| `PATCH /system/migration-report` | `{"acknowledged": true}`: the user has seen it, so clients show no message about it. The report stays, for clients that store ids |
| `GET /system/update` | Whether there is a newer LedFx, as far as LedFx knows (`status`, `latest` with its version and notes), how this one was installed (`installation`), and whether it can install the newer one itself (`can_install`). `last_install` says what came of the last update |
| `POST /system/update/check` | Look now, because the user wants to know, and answer the same. Never send it by itself: LedFx asks GitHub then, whatever the setting `check_for_updates` says. Not with `--offline`, nor when this LedFx is no release |
| `POST /system/update/install` | Update LedFx to its newest release; answers 202 with a job. LedFx ends when it is done, and the new one starts. Only when a person asks for it |
| `GET /system/crash-report-example` | A crash report as LedFx would send it, for an error that did not happen, to show before you ask |
| `GET /system/support-package` | One zip file for a report about a problem, without passwords, names and addresses: see below |
| `GET /system/problem-recording` | Whether LedFx records what it does for the support package, since when and for how long |
| `POST /system/problem-recording/start`, `…/stop` | Start recording, then let somebody make the problem happen; stop, and keep it for the support package |
| `DELETE /system/problem-recording` | Throw the recording away, also while it runs |
| `POST /system/shutdown`, `/system/restart` | Stop or restart, at once or after `{"delay_s": 5}` |
| `GET /clients` | The clients that said who they are over the websocket, of v2 or of v1 |
| `GET /serial-ports` | The serial ports of LedFx's computer; a device's `com_port` takes the `id` |
| `POST /notifications` | Show a notification in the tray: `{"title": "Hello", "text": "world"}` |
| `POST /logs` | Write a line to LedFx's log: `{"text": "…"}`, one a second for each address |

While LedFx installs an update:

- `can_install` can turn true some seconds after `status` is `available`, as LedFx checks the
  new version first. `cannot_install_reason` says so until then, and else why not.
- The job's `progress` has what LedFx is `doing`: `downloading` with a `percent`, `checking`,
  then `installing`. `can_cancel` turns false after the download. A second request gets the
  same job, whose id is also `install_job_id` in `GET /system/update`.
- When the job has `failed`, its `problem` says why, and LedFx goes on as before.
- When it has `succeeded`, LedFx ends about a second later. The websocket closes, and the
  lights go dark until the new LedFx is there, for some seconds. That one doesn't know the
  job. Read `last_install` then: `succeeded`, or why the LedFx before it goes on.
- A restart in that second installs the update too. A shutdown before or in that second
  doesn't, and LedFx stays off.

The support package is for people to add to a report, where everybody can read it:

- `files` has the `name` and the `text` of each file in it: show them before somebody posts
  it, and say that no program finds everything. `zip_base64` is the zip with exactly these
  texts, to save as `file_name`. LedFx sends it nowhere and keeps no copy.
- A name, an id or an address of the user's is replaced by a word such as `[Light 1]`, the same one in
  every file. `[...]` stands where something was left out.
- It has what was recorded: a more detailed log, how fast each light was and when it was slowest, how busy the computer
  was, and who watched previews. There is one recording at most, which all clients share: read it again when the
  websocket says that `problem_recording` changed. It ends by itself after `longest_s`, and LedFx keeps it for an hour
  after its end. It doesn't survive a restart.
- Without one, LedFx first records for about 10 seconds. With `?record=false` it doesn't, and the file has no
  recording. A second request meanwhile gets the same file. The answer can have some megabytes, and says
  `Cache-Control: no-store`.
- It works in safe mode too. For a LedFx that doesn't start, `ledfx --support-package` writes
  the same file.

LedFx sends crash reports to its developers only when the user agrees. The
setting `crash_reports` in `GET /config` is `null` until somebody chooses: ask
then, once, and store the answer with `PATCH /config`, as `true` or `false`. It
holds at once. While `offline` in `GET /system` is true, LedFx sends none
whatever the setting says, so asking can wait.

It is the same with `check_for_updates`: LedFx looks for a new version by itself, when
it starts and about once a day, only when the setting is `true`. While it is `null`,
ask. There is nothing to ask when `offline` is true, when `is_release` in `GET /system`
is false, or when `installation` in `GET /system/update` is `home_assistant`, as Home
Assistant updates LedFx there. One `PATCH /config` can store both answers.

Now playing:

| Method and path | What it does |
|---|---|
| `GET /now-playing` | The track that plays and where in it (`position_ms`, `duration_ms`, `is_playing`), its cover with the gradients made from it, and the settings (`local_players` and `config`). `track` and `artwork` are `null` when nothing plays |
| `POST /now-playing/play`, `…/pause`, `…/next`, `…/previous` | Have the player do this. `actions` lists those that it can do now; another one is a 409. Spotify, through Soloist, and Music Assistant have some |
| `PATCH /now-playing` | Change only the settings you send, for example `{"config": {"gradient": {"enabled": true}}}` |

- `track.position_ms` is where the track is at the time of the answer, so the clock of
  the client doesn't matter. While `is_playing` is true, count on from there. After a
  pause, a resume, a seek or another length, the `now_playing` notice comes: read again.
  None comes as the track plays on, so there is no need to ask from time to time. A
  source that doesn't tell one of the three has `null` there.
- `track.song_id` is Spotify's id of the song. To start a scene at this moment, send it
  with `title`, `artist`, `duration_ms` and `position_ms` to `POST /song-moments`.
- `artwork.src` is LedFx's own copy of the picture: its path in the user's
  assets (`now_playing/now_playing.png`), which an effect's `image_source` takes.
  It can stay the same for the next cover; `artwork.hash` changes. The address
  the picture came from is not shown: it can hold a token.
- `local_players` says whether LedFx asks the media players on this computer what
  they play (Windows and Linux). It is off until the user turns it on, because
  artist and title then go to MusicBrainz to find a cover, also those of a song that
  Soloist plays. A Sendspin server, Soloist and Music Assistant set the track also when it
  is off, so `false` doesn't mean that nothing plays. Where LedFx can't ask the players,
  as on a Mac, `features.local_players` in `GET /system` is false. The switch then counts
  only for the covers of Soloist's songs.
- The gradient colors every virtual when its `virtual_ids` is `null`. A list
  there names at least one: to color none, send `"enabled": false`. The track
  text and the cover show on the virtuals in their list only, so an empty one
  means none.
- `track_text.preset_id` is the `id` of one of `GET /effects/texter2d/presets`,
  or `null` for the effect's own defaults.

Sendspin servers:

| Method and path | What it does |
|---|---|
| `GET /sendspin-servers`, `GET /sendspin-servers/{server_id}` | List the servers LedFx can take its audio from, or read one |
| `POST /sendspin-servers` | Add a server (`{"name": "Kitchen", "server_url": "ws://music.local:8927/sendspin"}`); the id is made from the name (`kitchen`) and stays the same |
| `PATCH /sendspin-servers/{server_id}` | Change `name`, `server_url` or `client_name`; audio from the server starts again with a new `server_url` or `client_name` |
| `DELETE /sendspin-servers/{server_id}` | Remove a server |

These answer 503 (`urn:ledfx:problem:unavailable`) when LedFx can't use
Sendspin: it needs Python 3.12 or later and the aiosendspin package.

A `server_url` is shown without a login, a query or a fragment, which can hold
a token: `secrets_set` is `["server_url"]` when the stored one has one. A URL
that is not `ws://` or `wss://` is shown as `""`. PATCH with the
`server_url` as shown keeps the stored one. When the stored one has a login or
a token, so does the shown URL written with the scheme in capitals, an empty
`?`, or `/` for an empty path, as a browser may write it; without one, the
URL sent replaces it. To remove a stored login or token and keep the same
server, delete the server and add it again.

Snapcast servers:

| Method and path | What it does |
|---|---|
| `GET /snapcast-servers`, `GET /snapcast-servers/{server_id}` | List the servers LedFx can take its audio from, or read one |
| `POST /snapcast-servers` | Add a server (`{"name": "Living Room", "host": "music.local"}`); the id is made from the name (`living-room`) and stays the same |
| `PATCH /snapcast-servers/{server_id}` | Change `name`, `host`, `port` or `client_name`; audio from the server starts again with a new `host`, `port` or `client_name` |
| `DELETE /snapcast-servers/{server_id}` | Remove a server |

A snapserver sends flac unless it is set to another codec. When
`features.snapcast_flac` in `GET /system` is false, LedFx can't decode flac, and
the server's stream must use pcm.

Integrations:

| Method and path | What it does |
|---|---|
| `GET /integrations`, `GET /integrations/{integration_id}` | List integrations, or read one: settings, whether it is on, how its connection is, and what is wrong with it |
| `POST /integrations` | Add an integration, switched off unless you send `active: true` (`{"type": "mqtt", "config": {"name": "Broker", "topic": "ledfx"}, "active": true}`). The answer does not wait for its connection |
| `PATCH /integrations/{integration_id}` | Change only what you send: `config` settings, `active`, and `dmx_paused` of a DMX input |
| `DELETE /integrations/{integration_id}` | Delete an integration |
| `POST /integrations/{integration_id}/devices/{device_id}/set-up` | Sound for WLED: change what a chosen WLED needs before it can follow the sound, and restart it; answers 202 with a job. Only when a person asks for it |
| `GET /integrations/{integration_id}/speakers` | Music Assistant: the speakers to choose from for the setting `speaker` |
| `GET`, `PATCH /integrations/{integration_id}/devices/{device_id}/wled-effect` | Sound for WLED: what a chosen WLED shows by itself and which effects it can draw, or choose another for one part of it |
| `GET`, `POST /integrations/{integration_id}/listeners` | QLC+: list the event listeners, or send values to QLC+ at each event (`{"event_type": "scene_activated", "filters": [{"name": "scene_id", "value": "scn_5h2k9w7qxc"}], "values": [{"widget_id": "3", "action": "press"}, {"widget_id": "4", "value": 128}]}`) |
| `PATCH`, `DELETE …/listeners/{listener_id}` | QLC+: change only what you send of a listener (`event_type`, `filters`, `values`, `active`), or delete it |
| `GET …/event-types`, `GET …/widgets` | QLC+: what a listener can listen to, and the widgets it can send to |
| `GET`, `POST /integrations/{integration_id}/mappings` | DMX input: list the mappings, or let DMX channels control lights (`{"type": "fixture", "channels": {"dimmer": 1, "r": 2, "g": 3, "b": 4}, "virtual_id": "vrt_1z6v9g5efs"}`) |
| `GET`, `PATCH`, `PUT`, `DELETE …/mappings/{mapping_id}` | DMX input: read a mapping, change only what you send of it (`{"active": false}`), put another in its place under its id, or delete it |
| `GET …/dmx` | DMX input: the DMX it heard last, in each universe, to find a light's channels |
| `GET …/osc` | OSC control: the messages that came last and what they did, and whether LedFx listens over UDP and TCP |
| `GET`, `POST /control-mappings` | List what the buttons and faders of phones, lighting desks and show programs do, or have one do something (`{"control": {"type": "osc", "message": "/1/fader1"}, "action": {"type": "brightness"}}`) |
| `GET`, `PATCH`, `DELETE /control-mappings/{control_mapping_id}` | Read one of them, change only what you send of it (`{"active": false}`), or delete it |

A stored effect whose type is no longer installed shows as
`{"type": "…", "config": {…}, "available": false}`; it cannot run until the
type is installed again. A stored device that LedFx could not load shows as
`{"id": "…", "name": "…", "type": "…", "available": false}`, after the others in
the list; it can be deleted, and any other use of it is a 409.
The same goes for a stored integration. One that did load has `"available": true`.
In the spec, `DeviceBase` and `IntegrationBase` are what the loaded ones of every type
have in common.

LedFx runs in safe mode when it could not load `config.json`, or not back it up before
changing it at the start: `config_error` in `GET /system` says why. Then every change
that would be saved, the start of an effect too, answers 409
(`urn:ledfx:problem:safe-mode`). Reads keep working, and so does what saves nothing:
`clear-effects`, `restore-effect`, flashes, `force-color`, calibration, `highlight`,
drafts, `PATCH /system`, a search, and activating or pinging a device or showing a test
pattern on it. Shutdown and restart work too, and import and reset end the safe mode.

`config_error` also says it when LedFx could not write `config.json`, for instance on a full
disk. That is no safe mode: changes work on, and LedFx tries again every few seconds. Once a save
works, `config_error` is null, and a `changed` notice about `system` says so. What isn't saved when
LedFx stops is lost.

A shutdown or restart that waits for its `delay_s` can't be called off. A restart
in the meantime, also that of an import or a reset, drops it.

Settings schemas, for making forms (`?language=` for [their texts](#texts-for-people)):

| Method and path | What it does |
|---|---|
| `GET /schemas` | List every settings schema: effects, devices, integrations, hubs, audio servers, now playing and LedFx's own config |
| `GET /schemas/{kind}` | List one kind: `effect`, `device`, `integration`, `hub`, `audio_server`, `now_playing`, `config`, or `effect_part` for what only another effect can run |
| `GET /schemas/{kind}/{type}` | Read one, for example `/schemas/effect/rainbow` or `/schemas/config/audio` |

- `schema` is JSON Schema (draft 2020-12), with the settings in the order a form
  shows them. `SchemaNode` in the [reference](#reference) says what each `x-ledfx-…`
  keyword in it means. `writeOnly` marks a secret, such as a password: `secrets_set` on
  the device or integration says whether it has a value. A `refresh_rate` has the rates
  that LedFx draws as `examples`. Any other number becomes the next lower one, or the lowest:
  send 94, and the answer has 60.
- MQTT's `topic` is required, and has no default. Its `examples` has a topic for a
  form to start with. Two LedFx on one broker need two topics: with the same one,
  each overwrites what the other publishes.
- A setting with `x-ledfx-picture` takes a picture: a `src` from `GET /assets`, or
  an http(s) URL. Empty means none. One with a `pattern` too, as in an effect that
  somebody built, takes no URL: upload the picture first (`POST /assets`).
- A setting can be required only while another has some value: an E1.31 device
  needs its `ip_address` while `transmission` is `unicast`. The schema says so
  with `if` and `then`, so a validator for JSON Schema 2020-12 checks it; with
  several, `allOf` has one pair for each. A config without the setting is a 422
  at `body.config.<setting>`, together with whatever else is wrong.
- A plugin type whose schema can't be made, or has a keyword the spec doesn't
  know, is left out, and the log names it.
- Beside it is what a form needs to know about the settings: `hidden` names those
  not to show, `advanced` those to show on request, and `restart` those that need
  a restart of LedFx. `hidden` wins over `advanced`, and clients ignore names the
  effect doesn't have.
- For LedFx's own config, `changeable` names the settings that `PATCH /config`
  takes. For a device or integration, `secret` names its passwords and tokens.
  The `action` of `silence_scene` is one of `oneOf`, and its `discriminator` says
  which one goes with each `type`. Its `x-ledfx-labels` go by `type` too.
- An integration's `name` is what people call it, and its `summary` says in one
  sentence what they get from it. `can_add` is false for a type that does nothing until
  a client does its part, so a client that doesn't should not offer it. The `summary`
  gives the reason.
- An integration type's `discoverable_with` names the search that finds what it
  connects to: `mqtt` for `POST /discovery/mqtt`, with the types `mqtt` and
  `mqtt_hass`, and `music-assistant` for `POST /discovery/music-assistant`. It is null
  for the others.
- A device type's `summary` says in one sentence what it is for. It is null for a
  type of an extension that doesn't say.
- A device type's `discoverable` is true when a search built into LedFx finds such
  devices, with `POST /discovery/{type}`. An extension can bring a search of its
  own, which doesn't count here.
- A device type's `found_by_itself` is true when LedFx looks for such devices by
  itself, or for the hub they are behind: `GET /found-devices` lists them.
  `has_to_be_on` says what people have to turn on first, in words to show them.
- A device type's `ask_when_adding` names the settings that only count while a
  device is added, or that the device doesn't tell. So offer them then, also beside
  a device that a search found: its `config` leaves them out. `create_segments`
  makes a virtual for each part of a WLED, an OpenRGB device or a Launchpad. One
  that is also in the `required` of the `schema` has to be filled in: `POST /devices`
  answers 422 without it. That is the `pixel_count` of a device that can't tell it:
  Adalight, Art-Net, DDP, Dummy, E1.31, Open Pixel Control, UDP Realtime, a strip on a
  Raspberry Pi's pins, and a Govee, whose `pixel_count` is its number of segments.
- `now_playing` has a schema for each part of `config` in `PATCH /now-playing`:
  `gradient`, `track_text` and `album_art`. `effect_id` is the effect that LedFx
  starts to show the text or the cover, whose presets `preset_id` takes.
  `uses_rows` says that it is made for a matrix, as for an effect.
- A `hub` is a type of bridge or server that devices are behind, and a device type
  has its type in `hub_type`. Such a device has no address, port or login among its
  settings: they are the hub's. `word` is what to call one in a sentence, and
  `nothing_behind` what to say when it has no devices to offer. `can_add` is false
  for a Hue bridge, which LedFx has to be paired with (`POST /pairing`). `changeable` names what
  `PATCH` takes.
- An `audio_server` is a type of server that LedFx can take its audio from:
  `sendspin` or `snapcast`. Its `schema` is what `POST /sendspin-servers` or
  `POST /snapcast-servers` takes, and `changeable` names what `PATCH` takes.
  `secret_parts` names a setting with an address that may have a secret in it: v2
  answers leave out a login, a query and a fragment. Sendspin is missing where
  LedFx can't use it.
- An effect's `summary` says in one sentence what it shows, and what in the music
  it follows: the beat, the bass, the volume or nothing. A second sentence says it if
  the effect can harm people with photosensitive epilepsy. `search_words` are other
  English words that people may search for, such as "logo" for Image. A saved
  effect has neither.
- An effect's `uses_rows` is true when it draws on the virtual's rows, so is made
  for a matrix. The `category` doesn't say that.
- Plugin schemas say `additionalProperties: true`, because a stored config may
  hold keys LedFx doesn't know. v2 requests refuse such keys.
- The answers change only when LedFx or its plugins do. Send the `ETag` back in
  `If-None-Match` to get a 304 with no body. `GET /translations/{language}` has one too.
  They come with gzip if your client accepts it, and the `ETag` is the same with and
  without it: a weak one, `W/"…"`.

Behaviour worth knowing:

- LedFx listens for devices while it runs, whether a page is open or not. It
  searches as soon as it has started, and when `find_devices` is turned on. After that it
  searches every ten minutes, and within a minute after its computer came onto another network. With
  `find_devices` off it does none of this, nor with `--offline`. What it finds is in
  `GET /found-devices`; it never adds anything automatically. To search now, use
  `POST /discovery/{type}`: what that finds comes into the list too, also with
  the setting off. MQTT brokers and Sendspin servers are only in the job's `result`.
- An entry's `next_step` says what a client does with it. `add`: create a device
  with its `type`, and `add` as the `config`. `pair`: its button has to be
  pressed. That is a hub, a Hue bridge, or a device, a Nanoleaf: send its `type`, and
  the address and port in `add`, to `POST /pairing`. The job's `progress` says what to
  do, as a Nanoleaf Skylight has no such button. `choose`: a hub
  that needs nothing, an OpenRGB server: send the same to `POST /hubs`, and let the
  user pick from its devices (`GET /hubs/{hub_id}/available-devices`).
  `change_address`: LedFx has this light, but at an address where it doesn't answer.
  Offer to give the device in `device_id` the entry's `address` as its `ip_address`.
- `GET /found-devices` leaves out all else that LedFx has already. It knows a WLED by its MAC
  address, a LIFX device by its serial number, a Nanoleaf by the name printed on it,
  MagicHome lights, Twinkly Squares and Art-Net nodes by their MAC address and a Govee
  by its device id, so also at a new address, once LedFx has connected to it at the old
  one, or a search has found it there. A node may not tell its MAC address, or
  have the same one as another: LedFx knows those only where they are. When LedFx has two
  devices for one light at different addresses, neither is listed, as it can't tell which
  one moved.
- LedFx gives a WLED, a LIFX device, a MagicHome light, a Govee or Twinkly Squares the
  new address by itself, once a further search finds the light at that one address only,
  and the old one doesn't answer as that light.
  Whether the device is `online` doesn't count: LedFx doesn't notice of every kind that
  it is gone. The device then changes as with a `PATCH`, notice included. So
  `change_address` stays only where LedFx doesn't: for a Nanoleaf, as LedFx would send
  its login there, for an Art-Net node, as two can have the same MAC address, when the
  device's `ip_address` is a name, when two lights answer as one, in safe mode, and with
  `find_devices` off.
- A WLED with another MAC address at a device's address isn't that device, if LedFx has a
  device for it, or finds the device's own WLED elsewhere. The device is then offline.
  So is a MagicHome light, a Govee or Twinkly Squares, once a search found the light of
  another device at its address.
- What says goodbye leaves the list at once, and what is silent for three searches
  in a row leaves it then. Something that is ignored stays, with `address` and
  `add` null while LedFx doesn't hear it.
- Anybody on the network can announce anything. So LedFx contacts nothing because
  of an announcement alone, but for a Hue bridge that it has and that no longer answers
  where it was. A `name` there is text from a stranger: show it
  as text only. A WLED gets the name its owner gave it once a search asks for it.
- When `state` is `failed`, LedFx can't look; `reason` says why, and it tries
  again every minute. While it is `listening`, `reason` can say that the computer is
  on no network, or that LedFx can't look for some kinds of device. In a container it
  says that LedFx may not hear the network, until it has heard something.
- An announcement can give any address. LedFx lists nothing at one that no device in
  the network can have: on the internet, `0.0.0.0`, a broadcast address, or one of
  LedFx's own computer (but for OpenRGB).
- Discovery adds no device: it lists what it finds in the job's `result`, each
  with the `type` and `config` to create the device with. `device_id` is the
  device LedFx already had there when the search found it, or null; it does not
  change afterwards.
- Devices can report the same name, and LedFx takes a name once. So the `name`
  in a `config` is numbered when it is in use, by another one in the `result`
  too: `Lamp (2)`.
- A WLED's `config` has its IP address. LedFx doesn't look up a name ending in `.local` that a device announced,
  as many computers would ask the internet provider's name server for it. Only a
  WLED whose host name the network's own name server knows is listed by that.
- A search for WLEDs listens for 5 seconds, and ends once each WLED it saw has
  answered or run out of time (14 seconds in all at most). Its `result` grows
  meanwhile, so a client can show what is there before the search ends. While
  one runs, another `POST` returns the same job.
- A search for LIFX devices listens for 5 seconds, and takes 10 at most when a
  device is slow to say who it is. It searches by broadcast and by mDNS, and
  fails only if neither can search the network. `device_id` goes by the
  serial number, so it is also there for a device whose address has changed.
- A search for MQTT finds only the brokers that announce themselves, and many
  don't. Home Assistant does announce itself, but not which broker it uses: that
  is often one on the same address, at port 1883. Offer both, and let the user
  type an address too. A broker found at port 8883 usually needs `tls: true`, and
  as its `ip_address` the name in its certificate.
- OpenRGB doesn't announce itself. LedFx finds only a server on its own computer, at the
  usual port, and lists it in `GET /found-devices`; no `POST /discovery/…` looks for one.
  Add any other with `POST /hubs`. The list behind it leaves out the devices that LedFx
  can't drive: those without LEDs, and those without a direct mode.
- A search for Sendspin servers listens for 3 seconds, and takes 6 at most. It
  adds no server: send the `name` and `server_url` of one it found to
  `POST /sendspin-servers`. `server_id` is the server LedFx already had with
  that `server_url`, also when LedFx keeps a login or a token in it, or null. A
  `name` whose id another server has is a 409, so let the user change it.
  Without Sendspin, the search is a 503.
- A job's `status` is `running`, `succeeded`, `failed` (its `problem` says
  why) or `cancelled`. The last 100 jobs that finished can be read; older ones
  are a 404, as is every job after a restart.
- `POST /jobs/{job_id}/cancel` ends a job early, for every client that waits for
  it, and answers with the job once it has ended: usually at once, and within
  about a second at most. What it had found stays in its `result`, and the next
  `POST /discovery/…` starts a new search. A job that has finished stays as it
  is. One whose `can_cancel` is false, such as the look for a Launchpad, soon
  ends by itself: cancelling it is a 409.
- `POST /virtuals` takes `segments` beside `config`, so one request makes a
  complete virtual. If any part is refused, no virtual is made.
- `duplicate` copies a virtual's settings, segments (also those on a device that
  is gone), stored effect and what it remembers for other effects. The copy is
  off and changes no light until you switch it on. It is a virtual of its own,
  also when the original is a device's, and in no scene or set of pads.
- `PATCH` is all-or-nothing: if any part is refused, nothing changes. Arrays in
  a `PATCH` replace the stored array wholesale, so send every item complete.
- v2 never adjusts a value it was sent. A segment must name a known device and
  pixels inside it, start not after end. A `device_id` of `"gap"` names no
  device: its pixels are the empty cells of a matrix, and only their number
  counts. A virtual's gaps take at most 262144 pixels together. `pixel_count`
  includes them, as the effect draws them too; `led_count` does not, and
  counts a pixel that two segments share once.
  A segment whose device is gone or did not load stays in the virtual: its
  pixels count, in `led_count` too, and light nothing, and a `PATCH` may send
  it back unchanged, also when its `device_id` is an id from an older version.
  `frequency_min` must be below `frequency_max`, and `rotate` needs more than
  one row. Anything else is a 422 at the offending field and nothing changes.
- No answer has the value of a secret setting (a Nanoleaf's `auth_token`, an MQTT
  `password`), or the login of a Hue bridge. `secrets_set` on a
  device or an integration names those that have a value. A `PATCH` without the
  setting keeps its value; `null` or `""` clears it.
- An integration's stored secret goes only to the address it was entered for. A
  `PATCH` that changes the `ip_address` or `port`, or switches `tls` off, has to
  bring it along, or `null`. Without it, it is a 422 at the secret
  (`body.config.password`), of type `secret_needed_address_changed` or
  `secret_needed_tls_off`, and nothing changes. Ask the user for it,
  and send both. A device keeps its secrets, as its address can come from the
  router.
- An integration's `ip_address` is a host name or an IP address, and nothing
  else: one with a port, a scheme or a login is a 422. v1 can store such an address;
  v2 shows its host, or `""` when LedFx can't tell the host from a login. It
  stays until it is changed, so send only the settings that you change.
- `dmx_paused` keeps the DMX input off the lights, which go on with their
  effects: everywhere on the integration, or for one set of pads or one virtual.
  Each shows its own pause only, and LedFx keeps it when it restarts. `dmx_mapped`
  on a set of pads and a virtual says whether a DMX input controls it at all, so
  whether a pause does anything.
- A DMX input's mapping has an id that stays when it is replaced. Its `channels` have
  names: `button` for a `trigger`, `r`, `g` and `b` for a `color`, and `dimmer` too for a
  `fixture`. A new one needs all of them. A `PATCH` takes the settings that the mapping's type has. For another type,
  `PUT` a mapping in its place.
- A mapping that LedFx can't use, which v1 may have stored, shows as
  `{"type": "unusable", "id": "…", "stored": {…}, "errors": […]}`, with the refused
  fields as in a 422, their `loc` from `stored` on: put a usable one in its place,
  or delete it. A `PATCH` of it is a 409.
- The pads or virtual that a mapping names must be there, and a trigger's
  `pad_index` needs its `pad_set_id` (`venue_id` in v1, and in `stored`). A mapping
  that v1 stored beyond a bound of v2's bodies is shown as it is, so a `PUT` that
  sends it back can be a 422, which names the field. A `PATCH` checks only what it
  changes.
- A change of the mappings tells of the integration, and of each set of pads and
  virtual whose `dmx_mapped` changes. No notice tells of `GET …/dmx`, which changes many
  times a second: `subscribe_dmx` over the websocket follows it.
- A control mapping says what a button or a fader (`control`) does (`action`). Its
  `control` is an OSC message (`{"type": "osc", "message": "/1/fader1"}`) or a channel of
  DMX (`{"type": "dmx", "universe": 0, "channel": 5}`). Its `protocol` says what the DMX comes
  over, as each has universes of its own: for now that is `artnet`, and you can leave it out.
  A `control` names no integration: it is for each OSC control or DMX input that hears it, and
  stays when you delete that.
- `subscribe_controls` over the websocket finds the button or the fader that somebody uses. What
  runs on a desk can look like a hand, so show people what was found, with its value, before you
  set it up. When somebody moves another channel later, a message names that one instead, until
  you close the subscription. It works best when nothing else moves
  on the desk, or when what runs there has gone on for half a minute: LedFx learns all the time
  what moves by itself. So ask people to stop it or to wait, and to move their fader once more if
  the wrong one is shown. `used` is null when something moves and LedFx can't tell.
- For a button, the action is `start_scene`, `start_playlist`, `next_scene`,
  `stop_playlist`, `lights_off` or `press_pad`. A button has one mapping. `lights_off`
  and `press_pad` have `when_pressed`: `switch` changes it with each press, and `follow`
  has it on for as long as the button is held.
- For a fader, the action is `brightness` or `effect_slider`, of one light (`virtual_id`) or
  of all (`null`). A fader can have several mappings, each for another light, setting or
  effect. One for the same as another, or a button's beside a fader's, is a 409 that names
  the other one in `in_use_by`.
- `effect_slider` moves a number of the effect that a light runs. `setting` is its name in
  the effect's config, such as `speed`. The bottom of the fader is the lowest value that
  the effect takes, and the top the highest, or a part of that: `from_share` 0.2 and
  `to_share` 0.5 go from 20% to 50% of the way. With an `effect_type`, it moves only while
  the light runs that effect. Without one, it moves that setting of every effect that has it.
- When several mappings of one fader fit a light, those with an `effect_type` go before those
  without, and one for the light goes before one for all lights. But what is for the
  light always goes before what is for all. Both of two that differ only in their `setting`
  move. One with an `effect_type` takes the place of one without that is the same otherwise.
- The `message` of a `control` of type `osc` is the OSC address, and behind it the texts that
  come with it, each after a space: grandMA3 sends `/13.13.1.6.1 Flash` and
  `/13.13.1.6.1 FaderMaster`. Its value is the last number. 0 lets a button go, and
  everything else presses it, no number too. A fader is at its bottom at `sends_at_bottom`
  and at its top at `sends_at_top`, which can be less. All mappings of a fader share
  them: leave them out to keep them, and a change counts for all.
- A channel of DMX goes from 0 to 255. As a button, it is pressed at 128 and more, and let
  go at 96 and less. Every change of it counts, whether a hand, a cue or a chase makes it.
  What comes first after a silence of the desk (`stale_timeout` of the DMX input) is no
  change: it says where the faders are. So for a program that sends DMX only when something
  changes, set `stale_timeout` to 0, or LedFx takes each first move after a silence for that.
  And a desk that restarts within that time does move the lights. A virtual or a set of pads
  with `dmx_paused` is left out, but for the brightness of all lights, scenes, playlists and
  `lights_off`.
- The scene, playlist, pad, light or effect of a new `action` must be there. If it is deleted
  later, the mapping stays and does nothing until you give it another.
- `GET /control-mappings/outcomes` says what each mapping did last, over OSC and DMX alike
  (`outcome`). No notice tells of a change, so read it again. `GET …/osc` says it of each message that came, set up or not.
  `not_now` is one for another effect than the one that runs, one for a setting
  that this effect doesn't have, one that another mapping of the same fader goes before, or a
  channel of DMX for a light that keeps DMX off. `failed` has a `why`, and `not_now` has
  one when no effect has the setting.
- An integration that is switched on and can't connect has a `trouble`: a `reason`
  in one sentence for people, `since`, the time it stopped working, and a `code`
  for your program, such as `wrong_login` or `no_answer`. The spec lists the
  codes. Treat one that you don't know as `other`. While it keeps failing,
  `since` stays, and `reason` and `code` are the latest ones.
- An integration's `status` is `off`, `connecting`, `connected` or `failed`. While
  it is `connecting`, LedFx goes on trying: a `trouble` beside it says what went
  wrong last. `failed` means that LedFx gave up:

  | Type | `connected` | `failed` |
  | --- | --- | --- |
  | MQTT, Home Assistant | the broker accepted the login | the address can't be the name of a host, or `tls` is on and the `ca_certificate` can't be used. Else LedFx goes on trying, also after a wrong login |
  | QLC+ | QLC+ answered | the address was not found when it was switched on. Else LedFx goes on trying |
  | DMX input | LedFx listens. It doesn't say whether a desk sends: `GET …/dmx` does | LedFx can't listen, for example because another program has the port |
  | OSC control | LedFx listens over UDP, TCP or both: `GET …/osc` says which, and why not the other | it can't listen over either |
  | Spotify | Soloist is logged in, as somebody has chosen it as the speaker in the Spotify app. It stays so while another speaker plays. While it is `connecting`, the `trouble` says that Soloist does not answer (`no_answer`), or that nobody has chosen it yet (`wrong_login`) | never |
  | Music Assistant | the server accepted the `token` | it refused the `token` (`wrong_login`), or there is none. Else LedFx goes on trying |
  | Sound for WLED | LedFx has somewhere to send. Whether each chosen WLED can follow is in `devices` | `send_to` is `chosen`, and `device_ids` is empty. While it is `connecting`, the `trouble` says which WLED was not found, that the computer is on no network, or (`in_use`) that another device sends on the same port. LedFx sends to all it can reach meanwhile |

- The `devices` of a Sound for WLED integration say of each chosen WLED whether it can
  follow the sound: a `state`, and a `reason` for people. LedFx only reads that from
  the WLED, every half a minute while the integration is on. `changes` lists the
  settings that `POST …/devices/{device_id}/set-up` would change (`{"setting": "port",
  "now": 11988, "then": 11990}`): show them before you offer it. The WLED restarts, and
  some need minutes to get back into their Wi-Fi: the job waits up
  to 10 minutes, and the `state` is `restarting` meanwhile. `set_up_job_id` is the last such
  job, so a client that comes later can follow it too. The WLED then shows what it shows after being switched on: say
  before the press that an unsaved effect or color is gone. LedFx then compares all settings of the WLED with those
  from before: `also_changed` in the job's `result` names each that differs and should
  not, and is normally empty. LedFx offers no `changes` for a WLED whose version it doesn't
  know (`unknown_settings`), or that it can't set up without changing something else
  (`cannot_set_up`): `reason` then says what to choose in the WLED itself.
  `lit_by_ledfx` is true while LedFx lights the WLED, also with a draft or a pad on a light
  that is off: the WLED's own effects don't show then.
- `GET /integrations/{integration_id}/devices/{device_id}/wled-effect` says what a chosen
  WLED shows by itself, and lists the `effects` that it can draw. `follows` has `volume`
  for those with ♪ in WLED, and `frequencies` for those with ♫. `segments` says what each
  part of the WLED shows: its `wled_effect_id` is the `id` of one of these effects, and has
  nothing to do with `/effects`. A segment can be a strip beside a matrix: an effect with
  `needs_matrix` is mostly a plain color on a segment without `is_matrix`. If no segment is
  a matrix, such effects are left out.
- `PATCH …/wled-effect` with a `segment_id` and a `wled_effect_id` chooses another for one
  segment. As in WLED, the effect comes with its own speed, intensity and other settings, and
  with its own palette if it has one: the segment loses those that it had, unless it shows this
  effect already. LedFx changes nothing else: not its colors, not the other segments, not the
  brightness, and not what is switched on or off. If `runs_playlist` is true, say first that
  this ends the playlist. The WLED also no longer counts as showing its preset, and doesn't
  save the effect. It doesn't pass this change on to other WLEDs, but its next change of its
  own, of the brightness for example, brings the effect to those that follow its effects. If
  the WLED shows another effect afterwards, that is a 409. After a 503 the effect can have
  changed all the same: read it again.
- LedFx asks the WLED each time, so ask when a person opens the list, not every few seconds.
- With `tls: true`, an MQTT or Home Assistant integration connects over TLS, and
  checks the broker's certificate and that it is for the `ip_address`. For a
  broker with an authority of its own, `ca_certificate` is the path of its PEM file
  on the computer LedFx runs on.
- `active: true` on an integration that is on already keeps its connection. To try
  again after it `failed`, switch it off and on, or change its settings.
- A Spotify integration follows [Soloist](https://developer.spotify.com/personal/documentation/soloist),
  Spotify's own speaker program, on LedFx's computer (`soloist --ws 127.0.0.1:9090`):
  the song is in `GET /now-playing`.
- A Music Assistant integration follows what plays on the speakers of that server: the song
  is in `GET /now-playing`. It needs an `ip_address` and a long-lived access `token`.
  `speaker` is the id of the one that counts, from `GET …/speakers`. Empty, it is the first
  one that plays, until that stops. That list is a 409 while the integration is not
  connected, so let the user add it first, and choose a speaker then.
- An event with its filter has one listener; a second one is a 409, also when a
  `PATCH` would make it. A listener keeps its id when its event changes. Send
  `filters` with another `event_type`: an event has only its own.
- `GET …/event-types` lists the events that a QLC+ listener can wait for, with
  each filter's values and a `label` to show for each. An effect is filtered by
  its type (`{"name": "effect_type", "value": "rainbow"}`), and a scene by its id:
  neither changes with the name. Without a filter, every effect or scene counts.
- A listener sends a `value` from 0 to 255 to a QLC+ slider, and an `action` to any
  other widget. `GET …/widgets` lists the `actions` of each: `press` for a button,
  and `release` too for one that flashes; `on` and `off` for audio triggers. A
  press switches a toggle button on, and the next one switches it off again. The
  same goes for a blackout button, and QLC+ doesn't tell whether a blackout is on.
- An action that the widget doesn't have is a 422, but only while LedFx is
  connected to QLC+: otherwise it can't tell.
- An answer has the `value` or the `action` that was sent, and null for the other.
  It can be sent back as it is. A request with both is a 422.
- v1 stores a number for every kind of widget, so v2 shows a `value` for what v1
  made. To a button, 255 is `press` and 0 is `release`.
- `GET …/widgets` asks QLC+ each time: a 409 when the integration is not
  connected, and a 503 when QLC+ does not answer.
- A device's `online` is false when LedFx last failed to reach it. LedFx only
  tries while something uses the device, so `true` on an unused one means that
  nothing is known to be wrong. `POST …/ping` asks the device itself.
- `contact` says whether the device, or the bridge or server that it is behind,
  answered when LedFx last set it up: `answered`, `no_answer`, or `unknown`. LedFx
  asks nothing more for it. An HTTP error is an answer too; another WLED, or a
  web server that is no WLED, is `no_answer`. LedFx asks a WLED, a LIFX, a
  Nanoleaf and a Hue bridge when it starts and when they are added, and other types
  only once something uses them. Most that take plain UDP, such as Art-Net, DDP and E1.31, never
  answer, and stay `unknown`. So a light that nothing uses can be `online` with
  the contact `no_answer`: nobody answered at its address. **It can be old**: LedFx
  asks again only when something uses the light. A ping doesn't change it, nor does
  what LedFx asks while a light streams (but for a WLED) or when it lets go of it.
  With another address or port it is `unknown` until LedFx asks there.
- `mac_address` lets another program, such as Home Assistant, see that it has the same
  light. LedFx tells a WLED's, once it has reached it. It is null for all other types:
  what LedFx knows them by isn't always the MAC address of the light. With another
  address it is null until LedFx reaches a WLED there.
- An offline device has a `trouble`: a `reason` in one sentence for people, and
  `since`, the time it stopped working. Its `code` is `hub` when the
  bridge or server that it is behind can't be used, or null: devices don't name
  other kinds of trouble yet. While LedFx keeps failing, `since` stays
  and `reason` is the latest one. A failure with new settings starts a new
  `since`. The trouble can be old: a device keeps it while nothing uses it, until
  LedFx reaches the device again or restarts.
- A device whose LEDs form a grid says so in `rows` and `columns`, as the
  device itself reports it: a WLED set up as a matrix, a LIFX tile, a
  Twinkly curtain. Both are null when it reports none, or until LedFx has read it. LedFx
  reads a WLED's when LedFx starts, when the WLED is added, and every half minute
  while it streams. The grid of a WLED with several panels spans all of them,
  with any gaps between them, and its `pixel_count` counts the gaps too. The rows
  of the device's own virtual are the user's setting, and LedFx doesn't change
  them when a WLED reports a matrix.
- Adding a device whose address or name another one has is a 409 that names the
  other device. One that does not answer is a 503. A Nanoleaf added without
  credentials is paired first: until its button is pressed, that is a 409
  (`urn:ledfx:problem:needs-pairing`) whose `detail` says what to do. Then send the
  same request again. Behind a Hue bridge that doesn't accept LedFx it is the same
  409: pair with the bridge first.
- `blender_helper` of a virtual is always false: a Blender runs its effects itself, and needs
  no other virtuals for that. It is here for the integration for Home Assistant 1.0.0, which
  reads it.
- A Blender runs its `mask`, `foreground` and `background` itself. Its effect has
  `parts` beside `type` and `config`, with all three names, each `{"type", "config"}` or
  null. While one is null, the Blender is dark. `parts` of its entry in
  `GET /schemas/effect` has the name, the title and a description of each, and
  `usable_as_part` says which effects can be one. A part has no parts, no transition and
  isn't switched off by itself. Its preview has as many pixels and rows as the virtual's.
- A part can also be `another_light`: it shows what another virtual does. `virtual_id`
  names that, and `fit` says how its picture gets the size of this one. No virtual can
  run it, so its schema isn't with those of the effects but in
  `GET /schemas/effect_part`. If that virtual is gone or has shown nothing yet, all of the
  Blender is dark. The main brightness counts once, for the Blender.
- v1 has no parts. Its Blender names a virtual in each of the settings `mask`,
  `foreground` and `background`: those of the parts `another_light`, and `""` for any
  other. A client of v1 that sends `""` back leaves such a part as it is.
- `PUT …/effect`, a scene's entry and a preset take `parts` too. An effect or an entry of a
  scene that is sent without them keeps those that it had, and `{}` is for none. `PATCH` of a
  preset does the same. `null` means the same as leaving them out, and for one part none. A built-in
  preset has none, and leaves those of the virtual as they are.
- An effect setting that names a virtual (`virtual_id` of `another_light`,
  radial's `source_virtual`) takes the id of a virtual there is,
  or `""` for none. Any other id is a 422 at `body.config.<setting>`, but for
  `unknown` in `source_virtual`. Settings a request leaves out are not checked.
- Responses show stored values even when they lie outside the bounds v2 accepts
  in a request. A `PATCH` holds only the settings it sends to those bounds: a
  stored value beyond them (v1 and old files can store one) is kept and does not
  block a change to anything else. A client that sends back a whole config it
  read must drop such a value or fix it, or the `PATCH` is a 422.
- New plugins add new branches to response unions. This is additive, so a
  client must treat an unknown `type` as `UnknownPlugin` and not fail.
- `PUT …/calibration` turns calibration on for `duration_s` seconds (1 to 3600), so
  it ends when the client is gone. Send it again to keep it on: the highlight stays.
  `DELETE` ends it and the highlight.
- `PUT /devices/{device_id}/test-pattern` shows `parts` in place of what runs on
  the device, also while the lights are off or the sending is paused. `start` and `end` are inclusive and
  numbered as in a virtual's segments, a later part covers an earlier one, and
  the rest is black: an empty list is all black. A part past the last pixel is a
  422 at `body.parts.<n>.start` or `…end`. The global brightness applies, so at 0
  the device stays black. It ends after `duration_s` seconds (1 to 3600, 60
  unless you say so) or with a `DELETE`, and what runs on the device shows
  again. Send it again to go on. A device that is offline is a 503.
- `DELETE …/highlight` is idempotent. `PUT …/highlight` checks the device and
  the range first: an unknown device is a 422 at `body.device_id`, a range past
  the device's end is a 422 at `body.start` or `body.end` (whichever is past),
  and a negative or reversed range is a 422 at `body.start`. Only then, on a
  virtual that is not calibrating, is it a 409.
- `copy-effect` with an unknown id in `virtual_ids` is a 404 and nothing is copied, even if
  the source runs nothing. A source that runs nothing is a 409. A target that
  refuses the effect is passed over: `not_set` names it, and why, as it does when
  a scene is activated. That is a 200 even if no target takes the effect.
- Activating a virtual that cannot run (no segments, no effect to restore, a
  stored setting that no longer passes) is a 409, on `PATCH` and on starting an
  effect alike. Starting an effect makes the virtual active. A restart of the
  running effect (a color change, randomize, reset) keeps the virtual's pause
  state.
- `set-effect` without a `config` starts the effect type's defaults. In
  `set-effect`, `clear-effects` and `apply-config`, an unknown id in
  `virtual_ids` is a 404 naming each unknown id once, and nothing changes.
- `apply-config` counts each running effect once: `updated`, `skipped` (it has
  none of the settings) or `failed` (it refused them). `flip` and `mirror` are
  plain booleans.
- A preset shows every setting of its effect, those it does not store with their
  defaults. Every effect type has a built-in preset `reset`, its defaults, so
  `apply-preset` takes the type too. A built-in preset cannot be changed or
  deleted: that is a 409.
- `save-preset` with a `type` saves only an effect of that type. If another one runs by
  then, that is a 409 and nothing is saved. Send it when somebody chose what to save, as
  a scene or another person can start an effect in between.
- `save-preset` goes by the name that a preset has now. Under a name that it had before,
  it makes a second preset.
- `PATCH` on a preset merges `config` into its settings: one you leave out keeps
  its value. To replace them all, send every setting, for example the whole
  `config` of the effect a virtual runs.
- A preset is `active` when the running effect has all its settings, so several
  can be, or none. `diag` and `advanced` do not count: only the UI uses them.
  A virtual's `matching_preset_id` is the first of them, or null, and
  `matching_part_preset_ids` has the same for each part of a Blender
  (`{"mask": "cascade", "foreground": null, "background": null}`). It is empty for an
  effect that can have no parts.
- Applying a preset with a stored setting that its effect type no longer takes
  is a 409 naming the setting, and nothing starts.
- An entry of a scene has an `action`: `activate`, `stop` (clear the effect),
  `forceblack` or `ignore`. To `activate`, send the settings
  (`"effect": {"type": "rainbow", "config": {"speed": 2}}`) or a preset to follow
  (`"preset": {"type": "rainbow", "preset_id": "cascade"}`), whose settings the
  scene then takes each time it is activated.
- A read entry has both `effect` and `preset` when it follows a preset. In a
  request the preset wins, so `effect` must then have the preset's settings. To
  change a setting, send `"preset": null` with it; without that it is a 422.
  `matching_preset_id` names a preset that has the entry's settings. It is
  ignored in a request.
- An entry sent back as it was read is kept as it is, so a scene can hold a
  virtual, an effect type or a preset that is gone. A new or changed entry with
  one of these is a 422 at that entry.
- Creating a scene from what the virtuals run, and a snapshot, save `stop` for a
  virtual that runs nothing, so starting the scene makes it dark again. A paused virtual
  is saved with its effect, and a temporary effect counts as the one it replaced. A
  snapshot without `virtual_ids` leaves the scene's `ignore` entries as they are.
- A scene is `active` when its virtuals show what it gives them. A virtual that
  is gone does not count, and a scene with no other is never active. One that is
  switched off does not show its effect, so the scene is not active. The
  exception is a virtual that the scene itself leaves off, because it starts
  another one on the same pixels after it: that one must be off.
- LedFx starts the scene of a song moment when the song that plays now
  (`GET /now-playing`) gets to its `position_ms`, whatever plays it. The player must tell
  its position. LedFx knows the song by Spotify's id, if both have one. Else the title, the
  artist and the length have to fit: a remaster is the same song, and a live version, a remix
  or an edit is another one. A radio station tells no length, so its songs start nothing.
- A pause holds that scene back. A jump past its moment doesn't start it. After a jump
  back it starts again. A step of less than 2 seconds is no jump: players correct their
  position by that much. A moment that you store at the position where the song is starts
  its scene the next time.
- A moment of a song has one scene; a second one is a 409. The song and the position of a
  moment stay as they are: for another one, delete it and create a new one.
- A moment that v1 made has `duration_ms` `null`, and can have an empty `artist`.
- `GET …/removal` answers what a `DELETE` would do, and changes nothing. For a
  virtual or a device: the devices and virtuals that go, the virtuals, scenes,
  sets of pads and parts of now playing that change, the DMX mappings that then do
  nothing, and the integrations that no longer send to the device. For a scene: the playlists that go or lose it, the moments of songs and
  the listeners that go, and whether LedFx starts with it or shows it in silence. A
  playlist of every scene is not listed.
- v2 does not show a scene's `scene_midiactivate`, `scene_puturl` and
  `scene_payload`, which only v1 clients use. Every change through v2 keeps them.
- LedFx switches lights off that share LEDs with one that goes on, or that a device
  can't show beside it. The answers that switch a light on name them in
  `switched_off`: of `PATCH /virtuals/{virtual_id}`, `PUT …/effect`,
  `apply-preset`, `copy-effect`, `set-effect`, `POST /scenes/{scene_id}/activate`
  and the playlist player. Each entry has the `virtual_id` that went off, the
  `by_virtual_id` that took its place, and a `reason`: `same_leds` or `same_device`.
  A light that a scene stops itself is not among them. The light keeps its effect:
  `{"active": true}` brings it back, and switches the other one off. After a
  `restore_after_s` it comes back by itself. Until then the light has the same entry in
  `off_because`, also when no request of yours switched it off, as with the next
  scene of a playlist.
- `PUT …/effect` shows the light's transition, but not with `restore_after_s`: that
  effect cuts in, and the one from before comes back at once. Send `"transition": true`
  to fade both, or `"transition": false` to let a lasting effect cut in.
- `PUT …/effect` without a `config` restores the settings the virtual last used
  for the type; if one of them no longer passes the type's checks, that is a 409
  naming the field, and nothing starts.
- `PATCH /config` never restarts LedFx. `restart_required` in its answer says that
  a changed setting (such as `port`) waits for a restart. It stays true for
  later changes too, until LedFx restarts or the setting is back at the value
  that it had when LedFx started. Import and reset do restart LedFx by themselves: they
  answer 202 first.
- `audio.audio_device_id` takes the `id` of an input in `GET /audio/devices`, or
  `null` for the default one. An unknown id is a 422 at
  `body.audio.audio_device_id`. The input that is chosen already stays valid while
  it is unplugged, so a client can send back what it read.
- `POST /audio/devices/refresh` stops the sound that LedFx hears for a moment, also
  that of a Sendspin or Snapcast server. The chosen input stays chosen, also when
  the system has given it another number.
- An export names the secrets it leaves out in the hub, device or integration they
  belong to: `"secrets_left_out": ["password"]`. An import puts such a secret back
  when LedFx still has it for the same id, type and address (`ip_address` and
  ports), unless the file switches `tls` off. It lists the others in
  `secrets_to_enter`, for the user to enter again. For the login of a Hue bridge, that
  names each device behind it: pair with the bridge again.
- An `ip_address` with a login in it is left out the same way: the file has its
  host alone, or `""` when LedFx can't tell the host from the login. So is one
  with a path, a query, a fragment or a scheme other than `mqtt`, `mqtts`,
  `ws`, `wss` or `tcp`, which can hold a token. An import to another address
  names `ip_address` when the login of the stored one does not come back.
- A Sendspin server's `server_url` with a login, a query or a fragment loses
  them, and the server is marked; one that is not `ws://` or `wss://` becomes
  `""`. A path other than `/sendspin` can hold a token, so it is left out the same
  way: the file then has only the host and port. An import puts the whole address back
  when LedFx still has it. Else `secrets_to_enter` names the server, with
  `"section": "sendspin_servers"` and `"type": "sendspin"`.
- Of a device or integration whose type is not installed, the export leaves out
  the whole `config`, as LedFx can't tell what is secret in it.
- An import never lets anyone new reach LedFx. It keeps LedFx's own `host`,
  `allowed_origins`, `allowed_hosts` and `allow_null_origin`, and
  `settings_kept` names those in which the file differs. `PATCH /config` changes
  them. When `config.json` did not load, LedFx's own `host` is the default, which
  the whole network can reach. So it then takes the file's `host` if that is a
  loopback address, such as `127.0.0.1`. An import also keeps LedFx's own
  `crash_reports` and `check_for_updates`, and doesn't name them.
- An import brings the file's integrations, with the servers they connect to, such
  as an MQTT broker. LedFx connects to the enabled ones when it restarts, so a
  client should warn the user about a file from someone else.
- When `config.json` did not load, LedFx runs on the default settings until an
  import or a reset. `GET /config` shows those, and the export answers 409
  `config-not-loaded`: copy `config.json` itself instead.

## The websocket

`GET /api/v2/websocket` sends what changes while it happens. Changes to LedFx
itself go over REST. Every message is a JSON object with a `type`.

```text
LedFx   {"type": "hello", "client_id": "0f3c…", "api_version": "2.0.0"}
client  {"type": "subscribe_changes", "id": 1, "resources": ["virtual", "scene"]}
LedFx   {"type": "ok", "id": 1, "fps": null}
LedFx   {"type": "changes", "id": 1, "changes": [{"resource": "virtual", "id": "vrt_7k2m9x4qwe", "change": "changed"}]}
client  {"type": "close", "id": 1}
LedFx   {"type": "ok", "id": 1, "fps": null}
```

- **The client chooses each `id`** (0 to 4294967295). It names what the message
  opened until a `close` or the end of the connection. Used again, it replaces
  that. A connection can have 256 of them open.
- **A message that opens something gets one answer,** `ok` or `error`. An
  `error` has the `id` and the same problem as REST, changes nothing, and
  leaves the connection open. Its `id` is null when the message had none that is valid.
- **Later versions add messages.** Ignore a `type`, a `resource` or a kind of
  binary message you don't know. LedFx answers a `type` it doesn't know with an
  `error`.
- **A change notice has no values:** read the resource again, or drop it when `change` is
  `removed`. `"id": null` means all of them, or a resource that exists once. For a
  `preset` the id is the effect type, and for a `schema` it is `effect/` and the id of a
  saved effect.
- **What changes all the time** has a notice four times a second at most, such as a light
  while somebody moves a slider. The last one always comes.
- **Some notices follow from others:** a scene has one too when it becomes `active` or no
  longer is, a preset when a light begins or ceases to show it, a device when its
  `virtual_ids` or `active_virtual_ids` change or its hub's `trouble` does, a hub when
  what LedFx knows of it changes, a set of pads when its `pad_not_shown_on` changes, and an
  integration when a `lit_by_ledfx` in its `devices` does. LedFx looks for these at most
  four times a second, and may have sent one just before, so they come up to half a second
  after the virtual's.
- **Some changes have no notice:** what a scene or a virtual shows of a preset, which
  follows that preset, and the time left of a playlist's scene.
- **To miss nothing,** subscribe, wait for the `ok`, then read over REST. After
  a reconnect, do that again. While you are connected no notice is lost: those
  that wait for a slow client are merged.
- **Close codes:** 1012, LedFx is stopping or restarting; 1013, the client was
  too slow for its messages; 1011, LedFx made an error; 1009, a message took
  1 MB or more. Connect again after the first three. A JSON message that you
  send can be at most 64 KB. LedFx pings every 20 seconds.

**Previews** are binary messages, `PreviewFrame`, for a subscription such as:

```text
client  {"type": "subscribe_virtual_preview", "id": 7, "virtual_id": "vrt_7k2m9x4qwe", "max_pixels": 1024, "fps": 30}
LedFx   {"type": "ok", "id": 7, "fps": 30}
LedFx   <binary: 12 bytes of header, then the pixels>
```

| Bytes | Type (little-endian) | Meaning |
|---|---|---|
| 0 | uint8 | The kind: 1 for a preview |
| 1 | uint8 | Reserved |
| 2-3 | uint16 | Rows (1 for a strip) |
| 4-5 | uint16 | Columns |
| 6-7 | uint16 | Reserved |
| 8-11 | uint32 | The `id` of the subscription |
| 12- | uint8 | Red, green, blue of each pixel, row by row |

The AsyncAPI document says this for a program: `x-ledfx-binary-kind`,
`x-ledfx-binary-header` and `x-ledfx-binary-data` of each binary message.

A binary message has no version. **The layout of a kind never changes:** another
layout gets a kind of its own, which comes only to a client that asks for it when
it subscribes. Bytes 1, 6 and 7 are reserved: LedFx sends them as 0, and a client
ignores what they hold.

The colors are those the lights get. The setting `preview_max_fps` (1 to 120, by
default 120) caps the rate of every v2 preview:
a lower value saves work on a small computer. A preview is never faster than its
light is drawn, so the `ok` says the lowest of the rate asked for, that setting
and the light's refresh rate. An effect that takes longer to draw gives fewer
frames. A page that shows a large light small asks for `max_pixels` near the size
of the picture: at 120 frames a second, every pixel of a 512x512 light is 94 MB a
second for the network and the browser. A slow client gets only the newest frame.
The first frame comes at once: what the light shows now. A light that is not
being drawn, as while the sending is paused, sends no more. While the lights are
off, the previews show what the effects are at. The preview of a draft has the
draft's own colors: before the light's brightness, and not turned as the light is.
With `part`, such as `"mask"`, `subscribe_virtual_preview` shows what a Blender runs
itself there, before the light's brightness and whether or not the mix lets it be seen.
There are no frames while it has no such part.

**Diagnostics** (`subscribe_virtual_diagnostics`) come about once a second while
the virtual is drawn, for every effect, whatever its setting `diag` says. LedFx
measures only while someone listens.
A light is slow when `fps` stays below `target_fps`. If `render_ms_average` is high, its
own effect is slow; from 25 ms, LedFx draws it on a second thread and
`slow_lane` is true. So it does with the light that takes the longest when one
thread is too slow for all of them. If `late_ms_average` is high, its frames wait while LedFx
draws other lights. `sends_frames` is false while the virtual is drawn for its
preview only. `devices` has each WLED that the virtual has a segment on, with what
it says of itself. LedFx asks each WLED for that at most every 10 seconds, however many
listen, so it is up to 15 seconds old. It is null while the WLED has not answered or no
longer does, and its `fps` until it was asked since LedFx sends to it.
`sent_fps` is what LedFx really sent to it: over UDP,
a frame that repeats the one before is left out, so a picture that is still, or
moves in steps, has a low `sent_fps` and is no slow light. While `wifi_sleeps` is
true, frames can arrive in bunches, so that the light stutters.

**The spectrum** (`subscribe_spectrum`) is how loud each band of the sound is, as
the effects hear it. A `spectrum_bands` with the frequency of each band comes
before the first frame, and again when the settings change the bands. Each
`SpectrumFrame` is a binary message with the header above: kind 2, one row, a
column for each band, and then a little-endian 32-bit float for each. Its data
starts at byte 12, so JavaScript can read it as a `Float32Array`. It comes only
while LedFx listens to sound, which it does while an effect needs it.

**The sound's level** (`subscribe_audio_level`) comes ten times a second, the
first at once: `{"type": "audio_level", "id": 7, "level": 0.42}`. It is on the scale
of the audio setting `min_volume` and comes below that too, so that people can set
what counts as silence by eye. An open input that sends nothing counts as silent: 0.
The level is `null` while no input is open, and for a moment after one opens; with
Sendspin until its first sound. `null` comes once, until there is a number again.
Watching the level doesn't open the input.

**The part of a song** (`subscribe_song_part`) comes at once, and then whenever it
changes: `{"type": "song_part", "id": 7, "part": "drop"}`. It is `normal`, `build`,
`drop` or `breakdown`. LedFx learned these from electronic music and is sometimes
wrong, and it hears a drop about a second late. `null` means that LedFx hears nothing:
no input is open, or it has been silent for a second. LedFx works the part out only
while a client or an effect wants it. As with the level, this doesn't open the input.

**The signals** (`subscribe_signals`) are what a setting of a built effect can follow:
the sources of `GET /effect-node-types`. `sources` picks some of them. A level or a ramp
is a number from 0 to 1, as it comes from the sound, before `rise_ms` and
`fall_ms`. A hit is a count, so that none is missed between two messages. With a
`draft_id` they are what that draft hears, also while its `sound` is `test`.

**The log** (`subscribe_log`) starts with the latest lines from before. Each
`log` has one line or more, oldest first. It has what LedFx logs from the level
`info` up, without the login and query of any URL. `missed` says how many lines
were left out for a client that was too slow.

**The clients** say who they are with `join_clients`, and are then in
`GET /clients` until they close that id or go:

```text
client  {"type": "join_clients", "id": 2, "name": "Kitchen tablet", "client_type": "display"}
LedFx   {"type": "ok", "id": 2, "fps": null}
```

No two clients have one name. If another client has it, the answer is an `error` with
the status 409. With `null`, LedFx makes a name from the client's id. A client whose
network failed can find that its own name is still in use, until LedFx has noticed that
the old connection is gone: it tries again for up to about half a minute, or joins with
`null`.

Sent again with the same id, the message changes the name or the type. With another id
it is a 409. Any other message with the first id ends the membership, as it replaces
whatever has the id. The clients that said who they are over v1's websocket are in the
same list, and v1's `GET /api/clients` has those of v2 too.

A client that has joined can send the others a message, for example to keep two
screens on the same scene (before it has joined, that is a 409):

```text
client  {"type": "send_client_message", "id": 3, "topic": "scene_sync", "to": {"mode": "all"}, "payload": {"scene_id": "scn_4f8k2m9x4q"}}
LedFx   {"type": "ok", "id": 3, "fps": null}
```

The others get it under the id that they joined with:

```text
LedFx   {"type": "client_messages", "id": 2, "messages": [{"sender": {"id": "0f3c…", "name": "Kitchen tablet", "client_type": "display"}, "topic": "scene_sync", "payload": {"scene_id": "scn_4f8k2m9x4q"}}], "missed": 0}
```

| `to` | Who gets it |
|---|---|
| `{"mode": "all"}` | Every client but the sender |
| `{"mode": "type", "client_type": "display"}` | The clients of that type, the sender too if it is one |
| `{"mode": "names", "names": ["Wall"]}` | The clients with these names, as `GET /clients` has them |
| `{"mode": "ids", "client_ids": ["0f3c…"]}` | The clients with these ids of `GET /clients` |

LedFx passes the `payload` on without a look at it: an object of up to 2 KB as JSON
without spaces between its parts, as `JSON.stringify` writes it (413 if it is larger).
When nobody gets the message, the answer is a 409. For a slow client 64 messages wait,
and `missed` says how many before them were left out. LedFx has no login, so a client
takes a message for a hint and not for an order from someone it knows.

The clients of v1's websocket take part: they send with `broadcast` and hear
`client_broadcast`. Each of them hears every message, whoever it is for, and finds
in `target_uuids` whether it is meant. So a message is no place for a secret.

**Sound from a browser.** `open_sound_stream` makes the client one of LedFx's sound
inputs, with a name:

```text
client  {"type": "open_sound_stream", "id": 5, "name": "Kitchen tablet", "sample_rate": 48000}
LedFx   {"type": "ok", "id": 5, "fps": null}
client  <binary: 12 bytes of header, then the samples>
```

`GET /audio/devices` lists it as an input of the kind `web`, and `PATCH /config` chooses
it, as any other. It ends with a `close` of that id, or with the connection. When the
chosen input sends nothing for a quarter of a second, or has ended, LedFx hears silence.
It listens again when a stream of that name opens. If several streams have one name,
LedFx hears the one that opened last, and the one before it once that has ended. A client
of v1's websocket and one of v2's shouldn't use the same name: they would disturb each
other.

A browser gives a page the microphone and an `AudioWorklet` only over `https`, or on
`localhost`: see [LedFx over HTTPS](howto/https.md).

Each `SoundBlock` is a binary message with the header of a preview: kind 3, one row, a
column for each sample, the `id` of the stream, and 0 in the reserved bytes. Then
comes a little-endian signed 16-bit integer for each sample of one channel. The limits:

| | |
|---|---|
| Sample rate | 8000 to 384000 a second |
| One block | up to a tenth of a second |
| In all | as much sound as is played and a tenth more, and a quarter of a second at once after a pause |
| Streams | 4 for each connection, with those of pictures |

LedFx leaves out what is over a limit. For that, and for a block that isn't right, it
sends an `error` with the `id`, at most one a second for each stream. The stream goes on.

**Pictures from a browser.** `open_picture_stream`, with a `name`, lets the client send
what it draws to the lights that have the Frontend effect. Each `Picture` is a binary
message with the same header: kind 4, its rows and columns, and the `id` of the stream.
Then come the red, green and blue of each pixel, a byte each, row by row from the top
left. The effect fits a picture to its lights, so a larger one than they need is only
more work.

A picture has at most 65536 pixels, such as 256 rows of 256 or 128 rows of 512. LedFx
takes 60 a second, and 15 at once after a pause. What is over that is left out, with an
`error` as for sound.

The effect shows one stream at a time: the first that sends a picture, until that has
sent none for 3 seconds and another one does. When a stream ends, its last picture stays.
An effect that starts shows nothing until the next picture comes, so send a still picture
again from time to time.

**A lighting desk** (`subscribe_dmx`): what a DMX input hears, so that a
client can show which channels move. The first `dmx` comes at once. After
that, all universes come again whenever a value changes, at most as often as the
input's setting `update_fps` says.

**Buttons and faders** (`subscribe_osc`): the OSC messages that come, and what they did,
so that a person can press a button to choose what it does. The first `osc` comes at once.
After that it comes again whenever something changes, at most ten times a second: a
button that was pressed and let go meanwhile has a higher `times`.

**Which button or fader somebody uses** (`subscribe_controls`): nothing comes until they use
one. Then a `control_in_use` has its `control`, for a new control mapping, and the `lowest`
and `highest` that it sent, for the range of a fader over OSC. Each time it sends something
else, another one comes. On a desk, LedFx leaves out channels that don't stand still
for a second, and those that move together, as in a chase, a fade or a color. While
only such ones move, `used` is null. A single channel that a cue moves looks like a hand.

The messages and their fields are in an AsyncAPI 3.1 document, at
`/api/v2/asyncapi.json` and in the repository at
`openapi/ledfx-v2-asyncapi.json`. Every client message also has its `type` and
`id`.

<!-- websocket messages: start. Written by python -m tests.api_v2.live_message_tables -->

| Client message | Fields | What it does | LedFx sends later |
|---|---|---|---|
| `close` | - | End what the message with this id opened. | - |
| `join_clients` | `name`, `client_type` | Say who you are, and hear what other clients send you. | `client_messages` |
| `open_picture_stream` | `name` | Send pictures to the lights that have the Frontend effect. | - |
| `Picture` | binary | The next picture. | - |
| `open_sound_stream` | `name`, `sample_rate` | Be one of LedFx's sound inputs, and send it sound. | - |
| `SoundBlock` | binary | The next piece of sound. | - |
| `send_client_message` | `topic`, `to`, `payload` | Send a message to other clients that joined, of v2 or of v1. | - |
| `subscribe_audio_level` | - | Hear ten times a second how loud the sound is. | `audio_level` |
| `subscribe_changes` | `resources` | Hear which resources change. | `changes` |
| `subscribe_controls` | - | Find the button or the fader that somebody uses from now on. | `control_in_use` |
| `subscribe_device_preview` | `max_pixels`, `fps`, `device_id`, `rows` | Watch what a device is sent, or would be if the lights weren't off. | `PreviewFrame` |
| `subscribe_dmx` | `integration_id` | Follow the DMX that a DMX input hears. | `dmx` |
| `subscribe_draft_preview` | `max_pixels`, `fps`, `draft_id` | Watch an effect that is being made, on a light or on none. | `PreviewFrame` |
| `subscribe_log` | - | Hear what LedFx logs, from the level info up. | `log` |
| `subscribe_osc` | `integration_id` | Follow the OSC messages that OSC control hears. | `osc` |
| `subscribe_signals` | `sources`, `draft_id`, `fps` | Hear what a setting can follow in the sound. | `sound_signals` |
| `subscribe_song_part` | - | Hear which part of a song plays, now and whenever it changes. | `song_part` |
| `subscribe_spectrum` | `fps` | Hear how loud each band of the sound is. | `spectrum_bands`, `SpectrumFrame` |
| `subscribe_virtual_diagnostics` | `virtual_id` | Hear about once a second how fast a virtual is drawn. | `virtual_diagnostics` |
| `subscribe_virtual_preview` | `max_pixels`, `fps`, `virtual_id`, `part` | Watch what a virtual shows. | `PreviewFrame` |

| LedFx message | Fields | What it says |
|---|---|---|
| `PreviewFrame` | binary | What a light shows now. |
| `SpectrumFrame` | binary | How loud each band of the sound is now. |
| `audio_level` | `level` | How loud the sound is that LedFx hears now. |
| `changes` | `changes` | What changed since the last one of these, each thing once. |
| `client_messages` | `messages`, `missed` | New messages from other clients, oldest first. |
| `control_in_use` | `used` | The button or the fader that somebody uses now. |
| `dmx` | `universes` | The DMX that a DMX input hears. |
| `error` | `problem` | A message was refused, and changed nothing. The connection stays open. |
| `hello` | `client_id`, `api_version` | Always the first message. |
| `log` | `lines`, `missed` | New lines of LedFx's log, oldest first. |
| `ok` | `fps` | The message with this id was accepted. |
| `osc` | `osc` | What OSC control hears: the messages of buttons and faders. |
| `song_part` | `part` | Which part of a song LedFx hears now. |
| `sound_signals` | `levels`, `hits` | What a setting can follow in the sound now. |
| `spectrum_bands` | `frequencies_hz` | The bands of the spectrum, before its first frame and whenever they change. |
| `virtual_diagnostics` | `fps`, `target_fps`, `sends_frames`, `render_ms_average`, `render_ms_min`, `render_ms_max`, `longest_gap_ms`, `late_ms_average`, `late_ms_max`, `slow_lane`, `devices` | How fast a virtual was drawn in the last second. |

<!-- websocket messages: end -->

## What v2 covers

v2 covers all of v1 but what it leaves out on purpose. These tables list everything
v1 serves and where it is in v2. Paths in the v2 column start with `/api/v2`.

Covered means that v2 can do each thing the v1 call does, sometimes with more
than one call. The options of a call can differ.

<!-- v1 coverage: start. Written by python -m tests.api_v2.v1_coverage -->

### Covered by v2

| v1 | v2 |
|---|---|
| `GET /api/virtuals` | `GET /virtuals`, `GET /system` |
| `POST /api/virtuals` | `POST /virtuals`, `PATCH /virtuals/{virtual_id}` |
| `PUT /api/virtuals` | `PATCH /system` |
| `GET /api/virtuals/{virtual_id}` | `GET /virtuals/{virtual_id}` |
| `PUT /api/virtuals/{virtual_id}` | `PATCH /virtuals/{virtual_id}` |
| `POST /api/virtuals/{virtual_id}` | `PATCH /virtuals/{virtual_id}` |
| `DELETE /api/virtuals/{virtual_id}` | `DELETE /virtuals/{virtual_id}` |
| `GET /api/virtuals/{virtual_id}/effects` | `GET /virtuals/{virtual_id}/effect`, `GET /virtuals/{virtual_id}/effect-history` |
| `PUT /api/virtuals/{virtual_id}/effects` | `PATCH /virtuals/{virtual_id}/effect`, `PUT /virtuals/{virtual_id}/effect`, `POST /virtuals/{virtual_id}/effect/randomize`, `POST /virtuals/{virtual_id}/effect/reset` |
| `POST /api/virtuals/{virtual_id}/effects` | `PUT /virtuals/{virtual_id}/effect`, `POST /virtuals/{virtual_id}/effect/randomize` |
| `DELETE /api/virtuals/{virtual_id}/effects` | `DELETE /virtuals/{virtual_id}/effect` |
| `POST /api/virtuals/{virtual_id}/effects/delete` | `DELETE /virtuals/{virtual_id}/effect-history/{effect_id}` |
| `GET /api/virtuals/{virtual_id}/fallback` | `POST /virtuals/{virtual_id}/restore-effect` |
| `PUT /api/virtuals/{virtual_id}/dmx_pause` | `PATCH /virtuals/{virtual_id}` |
| `PUT /api/effects` | `POST /virtuals/clear-effects`, `POST /virtuals/apply-config`, `POST /virtuals/set-effect` |
| `PUT /api/virtuals_tools` | `POST /virtuals/force-color`, `DELETE /flashes` |
| `POST /api/virtuals_tools` | `POST /flashes` |
| `PUT /api/virtuals_tools/{virtual_id}` | `POST /virtuals/{virtual_id}/force-color`, `PUT /virtuals/{virtual_id}/calibration`, `DELETE /virtuals/{virtual_id}/calibration`, `PUT /virtuals/{virtual_id}/highlight`, `DELETE /virtuals/{virtual_id}/highlight`, `DELETE /flashes/{flash_id}`, `POST /virtuals/{virtual_id}/copy-effect`. Not carried over: Ending all flashes of one virtual. In v2 each flash has an id, and ends by that |
| `POST /api/virtuals_tools/{virtual_id}` | `POST /flashes` |
| `GET /api/devices` | `GET /devices` |
| `POST /api/devices` | `POST /devices` |
| `GET /api/devices/{device_id}` | `GET /devices/{device_id}` |
| `PUT /api/devices/{device_id}` | `PATCH /devices/{device_id}` |
| `POST /api/devices/{device_id}` | `POST /devices/{device_id}/activate` |
| `DELETE /api/devices/{device_id}` | `DELETE /devices/{device_id}` |
| `GET /api/ping/{device_id}` | `POST /devices/{device_id}/ping` |
| `GET /api/effects/{effect_id}/presets` | `GET /effects/{effect_id}/presets` |
| `PUT /api/effects/{effect_id}/presets` | `PATCH /effects/{effect_id}/presets/{preset_id}` |
| `DELETE /api/effects/{effect_id}/presets` | `DELETE /effects/{effect_id}/presets/{preset_id}` |
| `DELETE /api/effects/{effect_id}/presets/{preset_id}` | `DELETE /effects/{effect_id}/presets/{preset_id}` |
| `GET /api/virtuals/{virtual_id}/presets` | `GET /virtuals/{virtual_id}/presets` |
| `PUT /api/virtuals/{virtual_id}/presets` | `POST /virtuals/{virtual_id}/apply-preset` |
| `POST /api/virtuals/{virtual_id}/presets` | `POST /virtuals/{virtual_id}/save-preset` |
| `GET /api/scenes` | `GET /scenes` |
| `PUT /api/scenes` | `PATCH /scenes/{scene_id}`, `POST /scenes/{scene_id}/activate`, `POST /scenes/{scene_id}/deactivate`. Not carried over: Activating a scene after a delay. Only the web page asks for it, to start a scene at a second of a song, and the scene still comes when the song is paused or skipped. A client that wants a delay waits and then activates |
| `POST /api/scenes` | `POST /scenes`, `PATCH /scenes/{scene_id}`, `POST /scenes/{scene_id}/snapshot` |
| `DELETE /api/scenes` | `DELETE /scenes/{scene_id}` |
| `GET /api/scenes/{scene_id}` | `GET /scenes/{scene_id}` |
| `DELETE /api/scenes/{scene_id}` | `DELETE /scenes/{scene_id}` |
| `GET /api/playlists` | `GET /playlists` |
| `PUT /api/playlists` | `POST /playlists/{playlist_id}/start`, `GET /playlist-player`, `PATCH /playlist-player`, `POST /playlist-player/stop`, `POST /playlist-player/next`, `POST /playlist-player/previous` |
| `POST /api/playlists` | `POST /playlists`, `PATCH /playlists/{playlist_id}` |
| `DELETE /api/playlists` | `DELETE /playlists/{playlist_id}` |
| `GET /api/playlists/{id}` | `GET /playlists/{playlist_id}` |
| `DELETE /api/playlists/{id}` | `DELETE /playlists/{playlist_id}` |
| `GET /api/venues` | `GET /pad-sets` |
| `POST /api/venues` | `POST /pad-sets` |
| `GET /api/venues/{venue_id}` | `GET /pad-sets/{pad_set_id}` |
| `PUT /api/venues/{venue_id}` | `PATCH /pad-sets/{pad_set_id}` |
| `DELETE /api/venues/{venue_id}` | `DELETE /pad-sets/{pad_set_id}` |
| `POST /api/venues/{venue_id}/override` | `PUT /pad-sets/{pad_set_id}/active-pad` |
| `DELETE /api/venues/{venue_id}/override` | `DELETE /pad-sets/{pad_set_id}/active-pad` |
| `PUT /api/venues/{venue_id}/pause` | `PATCH /pad-sets/{pad_set_id}` |
| `GET /api/colors` | `GET /colors`, `GET /gradients` |
| `POST /api/colors` | `POST /colors`, `PATCH /colors/{color_id}`, `POST /gradients`, `PATCH /gradients/{gradient_id}` |
| `DELETE /api/colors` | `DELETE /colors/{color_id}`, `DELETE /gradients/{gradient_id}` |
| `DELETE /api/colors/{color_id}` | `DELETE /colors/{color_id}`, `DELETE /gradients/{gradient_id}` |
| `GET /api/config` | `GET /config`, `GET /now-playing`, `GET /config/export`. Not carried over: `wled_preferences`, which LedFx stores and nothing reads, and the settings of v1's previews: `transmission_mode`, `visualisation_fps`, `visualisation_maxlen` and `ui_brightness_boost`. Nor `lifx_discovery_timeout`, which only `/api/find_lifx` waits for, nor `scan_on_startup`, which no longer does anything |
| `PUT /api/config` | `PATCH /config`, `PATCH /now-playing`, `POST /system/restart`. Not carried over: `wled_preferences`, which LedFx stores and nothing reads, and the settings of v1's previews: `transmission_mode`, `visualisation_fps`, `visualisation_maxlen` and `ui_brightness_boost`. Nor `lifx_discovery_timeout`, which only `/api/find_lifx` waits for, nor `scan_on_startup`, which no longer does anything |
| `POST /api/config` | `POST /config/import` |
| `DELETE /api/config` | `POST /config/reset` |
| `GET /api/audio/devices` | `GET /audio/devices` |
| `PUT /api/audio/devices` | `PATCH /config` |
| `GET /api/schemas` | `GET /schemas` |
| `GET /api/schemas/{kind}` | `GET /schemas/{kind}` |
| `GET /api/integrations` | `GET /integrations` |
| `PUT /api/integrations` | `PATCH /integrations/{integration_id}` |
| `POST /api/integrations` | `POST /integrations`, `PATCH /integrations/{integration_id}` |
| `DELETE /api/integrations` | `DELETE /integrations/{integration_id}` |
| `GET /api/integrations/spotify/{integration_id}` | `GET /song-moments` |
| `PUT /api/integrations/spotify/{integration_id}` | `PATCH /song-moments/{song_moment_id}` |
| `POST /api/integrations/spotify/{integration_id}` | `POST /song-moments` |
| `DELETE /api/integrations/spotify/{integration_id}` | `DELETE /song-moments/{song_moment_id}` |
| `GET /api/integrations/qlc/{integration_id}` | `GET /integrations/{integration_id}/listeners`, `GET /integrations/{integration_id}/widgets`, `GET /integrations/{integration_id}/event-types` |
| `PUT /api/integrations/qlc/{integration_id}` | `PATCH /integrations/{integration_id}/listeners/{listener_id}` |
| `POST /api/integrations/qlc/{integration_id}` | `POST /integrations/{integration_id}/listeners`, `PATCH /integrations/{integration_id}/listeners/{listener_id}` |
| `DELETE /api/integrations/qlc/{integration_id}` | `DELETE /integrations/{integration_id}/listeners/{listener_id}` |
| `GET /api/integrations/dmx_input/{integration_id}` | `GET /integrations/{integration_id}/mappings`, `GET /integrations/{integration_id}/dmx` |
| `POST /api/integrations/dmx_input/{integration_id}` | `POST /integrations/{integration_id}/mappings`, `PATCH /integrations/{integration_id}/mappings/{mapping_id}`, `PUT /integrations/{integration_id}/mappings/{mapping_id}` |
| `DELETE /api/integrations/dmx_input/{integration_id}` | `DELETE /integrations/{integration_id}/mappings/{mapping_id}` |
| `PUT /api/integrations/dmx_input/{integration_id}/pause` | `PATCH /integrations/{integration_id}` |
| `GET /api/assets` | `GET /assets` |
| `POST /api/assets` | `POST /assets` |
| `DELETE /api/assets` | `DELETE /assets` |
| `GET /api/assets_fixed` | `GET /assets` |
| `GET /api/assets/download` | `GET /images/content` |
| `GET /api/assets/thumbnail` | `GET /images/thumbnail` |
| `POST /api/get_gif_frames` | `GET /images/frames` |
| `GET /api/cache/images` | `GET /image-cache` |
| `DELETE /api/cache/images` | `DELETE /image-cache` |
| `POST /api/cache/images/refresh` | `POST /image-cache/refresh` |
| `GET /api/find_devices` | `POST /discovery/wled`, `POST /devices` |
| `POST /api/find_devices` | `POST /discovery/wled`, `POST /devices` |
| `GET /api/find_lifx` | `POST /discovery/lifx`, `POST /devices` |
| `POST /api/find_lifx` | `POST /devices` |
| `GET /api/find_openrgb` | `POST /hubs`, `GET /hubs/{hub_id}/available-devices` |
| `POST /api/find_openrgb` | `POST /hubs`, `GET /hubs/{hub_id}/available-devices` |
| `GET /api/find_launchpad` | `POST /discovery/launchpad` |
| `GET /api/sendspin/discover` | `POST /discovery/sendspin` |
| `POST /api/get_nanoleaf_token` | `POST /devices` |
| `GET /api/info` | `GET /system` |
| `GET /api/migration_report` | `GET /system/migration-report` |
| `POST /api/migration_report/ack` | `PATCH /system/migration-report` |
| `GET /api/check_for_updates` | `POST /system/update/check` |
| `POST /api/power` | `POST /system/shutdown`, `POST /system/restart` |
| `PUT /api/notify` | `POST /notifications` |
| `POST /api/log` | `POST /logs` |
| `GET /api/clients` | `GET /clients` |
| `GET /api/comports` | `GET /serial-ports` |
| `GET /api/now-playing` | `GET /now-playing` |
| `PUT /api/now-playing` | `PATCH /now-playing` |
| `GET /api/sendspin/servers` | `GET /sendspin-servers` |
| `POST /api/sendspin/servers` | `POST /sendspin-servers` |
| `PUT /api/sendspin/servers/{server_id}` | `PATCH /sendspin-servers/{server_id}` |
| `DELETE /api/sendspin/servers/{server_id}` | `DELETE /sendspin-servers/{server_id}` |
| `GET /api/snapcast/servers` | `GET /snapcast-servers` |
| `POST /api/snapcast/servers` | `POST /snapcast-servers` |
| `PUT /api/snapcast/servers/{server_id}` | `PATCH /snapcast-servers/{server_id}` |
| `DELETE /api/snapcast/servers/{server_id}` | `DELETE /snapcast-servers/{server_id}` |
| `GET /api/websocket` | `GET /websocket` |
| `GET /api/log` | `GET /websocket` |

### Not carried over

| v1 | Why |
|---|---|
| `GET /api/effects` | `GET /virtuals` shows the effect that each virtual runs |
| `GET /api/virtuals_tools` | It only lists tool names, and in v2 each tool is a path of its own |
| `GET /api/virtuals_tools/{virtual_id}` | It only lists tool names, and in v2 each tool is a path of its own |
| `DELETE /api/virtuals/{virtual_id}/presets` | It deletes no preset: it clears the effect, as `DELETE /virtuals/{virtual_id}/effect` does |
| `GET /api/schema` | The old schema format; `GET /api/schemas` replaced it in v1 already |
| `POST /api/assets/download` | The same as its GET |
| `POST /api/assets/thumbnail` | The same as its GET |
| `POST /api/clients` | A client reaches the other clients over the websocket |

<!-- v1 coverage: end -->

## Reference

<iframe src="_static/api-v2/index.html" title="LedFx API v2 reference"
        style="width: 100%; height: 80vh; border: 0;"></iframe>
