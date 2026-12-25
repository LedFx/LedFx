# Global Configuration API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

`PUT /api/effects` changes many virtuals at once. `action` says how: `apply_global` changes
some settings of the effects that run, and `apply_global_effect` starts an effect.
[`/api/effects`](api.md#apieffects) has the third one, `clear_all_effects`.

## apply_global

```bash
curl -X PUT http://localhost:8888/api/effects \
  -d '{
    "action": "apply_global",
    "gradient": "Viridis",
    "background_color": "black",
    "background_brightness": 0.3,
    "flip": "toggle"
  }'
```

At least one setting is needed:

| Field | Type | Description |
|---|---|---|
| `gradient` | string | The name of a gradient, such as `"Viridis"`, or a whole one: `"linear-gradient(90deg, rgb(255,0,0) 0%, rgb(0,0,255) 100%)"` |
| `background_color` | string | A color, such as `"red"`, `"#ff0000"` or `"rgb(255,0,0)"` |
| `background_brightness` | number | 0 to 1. A number outside that is taken as 0 or 1 |
| `brightness` | number | The same |
| `flip` | boolean or `"toggle"` | `"toggle"` turns the setting of each effect around |
| `mirror` | boolean or `"toggle"` | The same |
| `virtuals` | array of strings | The ids of the virtuals to change. Without it: all. An id that LedFx doesn't know is ignored |

Each effect gets those of the settings that it has. One that has none of them, or hides
them (`hidden_keys` in [`/api/schemas`](api.md#apischemas)), is skipped. The change is saved.

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Applied global configuration to 3 effects (skipped 1)"
  }
}
```

A value that isn't valid fails, and nothing changes. The `reason` is then for example
`Invalid value for "gradient": Invalid gradient: linear-gradient(90deg, badcolor 0%)`.

### Gradients

A name is looked up in the user's own gradients first, then in the built-in ones. Upper and
lower case matter.

A light that is given a gradient by its name follows it: a later change of that
gradient changes the light. A whole gradient is stored as it is.

A gradient also sets the colors of an effect, such as those for low, middle and high tones.
They are taken from the start, the middle and the end of the gradient. The background color
stays, unless you send one.

## apply_global_effect

```bash
curl -X PUT http://localhost:8888/api/effects \
  -d '{
    "action": "apply_global_effect",
    "type": "energy",
    "config": { "blur": 2 }
  }'
```

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | yes | The type of the effect |
| `config` | object | no | Its settings. The others get their defaults. `"RANDOMIZE"` doesn't work here |
| `virtuals` | array of strings | no | The ids of the virtuals. Without it: all. An empty list fails |
| `fallback` | boolean or number | no | Makes the effect a [temporary one](api.md#fallback-effects) |

```json
{
  "status": "success",
  "payload": {
    "type": "success",
    "reason": "Applied effect 'energy' to 4 virtuals (skipped 0, blocked 0, failed 0)"
  }
}
```

- *skipped*: ids that LedFx doesn't know.
- *blocked*: with a `fallback`, virtuals that another one streams to.
- *failed*: virtuals that didn't take the effect. If a setting in `config` isn't valid, that
  is all of them, and the `status` is `success` all the same.
