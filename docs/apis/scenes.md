# Scenes API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

A scene stores what virtuals do: for each one an effect with its settings, or that it
stops. Activating the scene brings that back.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/scenes` | [List all scenes](#get-apiscenes) |
| GET | `/api/scenes/{scene_id}` | [Get one scene](#get-apiscenesscene_id) |
| POST | `/api/scenes` | [Create or change a scene](#post-apiscenes) |
| PUT | `/api/scenes` | [Activate, deactivate or rename a scene](#put-apiscenes) |
| DELETE | `/api/scenes/{scene_id}`, `/api/scenes` | [Delete a scene](#delete-apiscenesscene_id) |

Most failures have HTTP 200, so look at `status`: see
[Requests and answers](api.md#requests-and-answers).

## Ids and names

LedFx makes a scene's id when it creates the scene: `scn_` and ten random characters. The
id never changes.

`PUT /api/scenes` and `GET /api/scenes/{scene_id}` also take the scene's name instead of
its id, or the name in another spelling: `movie-night` finds "Movie Night". A name that
fits more than one scene is refused, and the answer names them. Changing a scene with POST
and deleting one take only the id.

Two scenes can't have the same name. Case and spaces around the name don't count.

## The scene object

```json
{
  "name": "Living Room",
  "scene_image": "Wallpaper",
  "scene_tags": "ambient,relaxing",
  "virtuals": {
    "vrt_7k2m9x4qwe": {
      "type": "scroll_plus",
      "config": {
        "blur": 3.0,
        "mirror": true,
        "color_lows": "#ff0000"
      },
      "action": "activate"
    },
    "vrt_4n0q8s3tdb": { "action": "forceblack" },
    "vrt_9y5w1a7kcg": { "action": "stop" },
    "vrt_2c8h6j1xzp": { "action": "ignore" }
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | The scene's name. |
| `scene_image` | string | For the client: an icon's name, or a picture's URL or [asset path](assets.md#paths), with or without `image:` before it. Default `"Wallpaper"`. |
| `scene_tags` | string | Tags, separated by commas. |
| `scene_puturl`, `scene_payload` | string | A URL to call with the scene, and what to send to it. LedFx only stores them. The client has to make the call, and LedFx's own page doesn't. |
| `scene_midiactivate` | string | The MIDI button of the scene. LedFx only stores it, for the client. |
| `virtuals` | object | What each virtual does, by the virtual's id. |

An optional field that has no value is left out of the answers.

### Actions

`action` in the entry of a virtual says what activating the scene does to it:

| `action` | Effect on the virtual |
|----------|-----------------------|
| `activate` | Starts the effect `type`, with the settings of `preset` or those in `config`. |
| `forceblack` | Starts the effect `single_color` with the color `#000000`. |
| `stop` | Stops its effect. |
| `ignore` | Nothing. |

- Without `action`, an entry with `type` or `config` counts as `activate`, and an empty
  one (`{}`) as `ignore`.
- `preset` is the id of a preset of the effect `type`, LedFx's own or the user's:
  see [presets](api.md#apieffectseffect_idpresets). It goes before `config`. When there is
  no such preset at the activation, the effect starts with its default settings, which are
  the preset `reset`.
- LedFx checks only at the activation whether it has the effect and whether the effect takes
  the settings. An entry that can't be applied is skipped, and the log says why. One whose
  virtual is gone is skipped too. The answer is still a success.

### When a scene is active

The answers to GET have `active`. It is `true` when every virtual in the scene shows what
the scene has for it:

- `activate`: the virtual runs this effect with these settings. A setting that the scene
  leaves out counts as its default. `diag`, `advanced` and `gradient_name` are not compared.
- `forceblack`: it runs `single_color` with the color `#000000`.
- `stop`: it has no effect, is switched off, or its effect is only fading out.
- `ignore`: always.

A virtual that is switched off keeps its effect but doesn't show it, so it doesn't match
`activate` or `forceblack`. The exception is a scene that starts effects on two virtuals
that share pixels: the one started last switches the other off, and that is how they match.
Pausing all virtuals switches none off.

A virtual that no longer exists is not compared. A scene without any existing virtual is
not active. More than one scene can be active.

## GET `/api/scenes`

Returns all scenes by id.

```json
{
  "status": "success",
  "scenes": {
    "scn_5h2k9w7qxc": {
      "name": "Living Room",
      "scene_image": "Wallpaper",
      "virtuals": {
        "vrt_7k2m9x4qwe": {
          "type": "single_color",
          "config": { "color": "#ff0000" },
          "preset": "reset",
          "preset_category": "ledfx_presets"
        },
        "vrt_4n0q8s3tdb": {}
      },
      "active": true
    }
  }
}
```

When the `config` of a virtual has the settings of a preset, `preset` is that preset's id,
and `preset_category` is `ledfx_presets` for one of LedFx's own or `user_presets` for one of
the user's. An entry that was stored with `preset` and without `config` has no
`preset_category`.

## GET `/api/scenes/{scene_id}`

Returns one scene. `config` has the same fields as an entry of the list.

```json
{
  "status": "success",
  "scene": {
    "id": "scn_5h2k9w7qxc",
    "config": {
      "name": "Living Room",
      "scene_image": "Wallpaper",
      "virtuals": {
        "vrt_4n0q8s3tdb": { "action": "stop" }
      },
      "active": false
    }
  }
}
```

## POST `/api/scenes`

Without `id`, this creates a scene. With the `id` of a scene, it changes that one. An `id`
that no scene has is refused.

The body has the fields of [the scene object](#the-scene-object), and these two:

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | The scene to change. |
| `snapshot` | boolean | `true` stores what all virtuals do now, and ignores `virtuals`. Default `false`. |

- A new scene needs a `name`. Without `virtuals`, it is a snapshot.
- When you change a scene, a field that you leave out or send as `null` stays as it is. To
  empty a text such as `scene_tags`, send `""`. `virtuals` replaces all entries of the scene.
- A snapshot has an entry for every virtual: `type` and `config` of its effect, or `{}` for a
  virtual without one. Activating the scene leaves the virtuals with `{}` as they are.
- An entry with `preset` but no `type` is stored without the `preset`.

Create a scene from what the lights do now:

```bash
curl -X POST http://localhost:8888/api/scenes \
  -H "Content-Type: application/json" \
  -d '{"name": "Evening Vibe", "scene_tags": "ambient,relaxing"}'
```

Create one from presets and actions:

```bash
curl -X POST http://localhost:8888/api/scenes \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Party Mode",
    "virtuals": {
      "vrt_7k2m9x4qwe": {
        "action": "activate",
        "type": "scroll_plus",
        "preset": "gentle-rgb"
      },
      "vrt_4n0q8s3tdb": { "action": "forceblack" },
      "vrt_9y5w1a7kcg": { "action": "stop" }
    }
  }'
```

The answer has the stored scene, without `active`:

```json
{
  "status": "success",
  "scene": {
    "id": "scn_5h2k9w7qxc",
    "config": {
      "name": "Party Mode",
      "scene_image": "Wallpaper",
      "virtuals": {
        "vrt_7k2m9x4qwe": {
          "type": "scroll_plus",
          "action": "activate",
          "preset": "gentle-rgb"
        },
        "vrt_4n0q8s3tdb": { "action": "forceblack" },
        "vrt_9y5w1a7kcg": { "action": "stop" }
      }
    }
  }
}
```

## PUT `/api/scenes`

Does something with a scene. The body needs `id` and `action`:

| `action` | What it does |
|----------|--------------|
| `activate` | Activates the scene. |
| `activate_in` | Activates it after `ms` **seconds**, despite the name: a number from 0 to 86400 (24 hours). |
| `deactivate` | Stops the effect of each virtual in the scene, also when another scene started it. A virtual with `ignore` keeps its effect. |
| `rename` | Gives the scene the name in `name`. |

A scene has at most one delayed activation. Sending `activate_in` again replaces it, and
activating, deactivating or deleting the scene cancels it.

```bash
curl -X PUT http://localhost:8888/api/scenes \
  -H "Content-Type: application/json" \
  -d '{"id": "scn_5h2k9w7qxc", "action": "activate_in", "ms": 5}'
```

```json
{
  "status": "success",
  "payload": {
    "type": "info",
    "reason": "Scene Living Room will activate in 5s"
  }
}
```

## DELETE `/api/scenes/{scene_id}`

Deletes a scene. LedFx also takes it out of everything that uses it: playlists, the scene at
the start, the silence scene, moments in songs and QLC+ listeners. A playlist that had only
this scene is deleted too.

```bash
curl -X DELETE http://localhost:8888/api/scenes/scn_5h2k9w7qxc
```

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Scene 'scn_5h2k9w7qxc' deleted."
  }
}
```

`DELETE /api/scenes` with the body `{"id": "scn_5h2k9w7qxc"}` does the same. Its answer is
only `{"status": "success"}`.

## Events

A client can [subscribe](websocket.md#event-subscriptions) to these events of the websocket:

| Event | Sent when | Fields |
|-------|-----------|--------|
| `scene_activated` | a scene was activated | `scene_id` |
| `scene_deleted` | a scene was deleted | `scene_id` |
| `scene_names_changed` | a scene was created, renamed or deleted | none |
