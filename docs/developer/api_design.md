# How API v2 is designed

The rules for paths, methods and answers under `/api/v2`. They hold for every new or changed
route. A path can't change once LedFx 3.0.0 is out, so read this before you name one.
`tests/api_v2/test_api_design.py` holds what a machine can check, and lists what breaks a rule on
purpose, with the reason. What the routes do is in [the API v2 reference](../api_v2.md).

## In short

| Question | Rule |
|---|---|
| What is in a path? | Things, by a plural noun in kebab-case: `/playlists`, `/audio/devices` |
| Where does a thing live? | In one collection, whoever made it: `/colors` has the built-in ones and the user's |
| When is it below another thing? | When it can't be without it: `/effects/{effect_id}/presets` |
| What if there is only one? | A singular noun, without an id: `/virtuals/{virtual_id}/effect`, `/now-playing` |
| How do I change it? | `PATCH` with what changes. `PUT` only for the whole of it |
| What if no method fits? | `POST` to a verb below the thing: `/scenes/{scene_id}/activate` |
| What if it takes long? | `202` with a job |

## Paths

1. **Nouns, in the words people use.** The name says what one item is. An adjective or a
   preposition doesn't: `/found` or `/behind` leave open what they list.
2. **Collections are plural, segments kebab-case.** Parameters, query and JSON keys are
   snake_case. A parameter is named after its item: `/scenes/{scene_id}`. No abbreviations:
   `previous`, not `prev`.
3. **One kind of thing, one collection.** Built-in items and the user's are in the same one,
   the built-in first, and `builtin` tells them apart. Changing a built-in one is a 409.
   Pictures (`/assets`) do it in another way: the user's come first, and `source` tells them apart
   and chooses what is listed. Deleting a built-in one is a 422, as `path` is one in the user's assets.
   If an id works in two places of the API, both places name the same collection.
4. **Below another thing only what belongs to it.** Something that has an id of its own and can
   be without a parent is at the top, and refers to others by id (`virtual_id`). A draft of an
   effect is an example: it can be there before any effect is saved. Two levels of collections
   are enough.
5. **Two paths differ in more than one letter.** `/effect` next to `/effects` invites mistakes.
6. **A fixed word may stand where an id goes only if it can't be an id.** The ids that LedFx
   makes for what it stores have a prefix (`vrt_…`), so `/virtuals/clear-effects` is safe. The id
   of a built-in effect is a word, so a word below `/effects` must be none of those.
7. **What is identified by a URL or a file path is asked for in the query**
   (`/images/content?src=…`), as its slashes don't fit into a path.

## Methods

| Method | For | Answer |
|---|---|---|
| `GET` | Read. Changes nothing, ever | `200` |
| `POST` on a collection | Create. LedFx makes the id | `201`, the item, and `Location` |
| `PATCH` | Change what is sent, and leave the rest. A list is sent whole. Where people change different items of it at the same time, a second field takes only those: `changed_pads` | `200`, the item |
| `PUT` | Put a whole thing in place. What is left out is gone or back at its default | `200`, the item |
| `DELETE` | Delete, or end | `204` |
| `POST` on a verb | An action | `200` with what came of it, or `204` |

- A body in which everything is optional is a `PATCH`, not a `PUT`.
- What `GET` shows of a thing is changed at the same path. If a draft shows its `virtual_id`,
  `PATCH` on the draft moves it to another light.
- `PUT`, `PATCH` and `DELETE` can be sent twice without harm. `DELETE` of an unknown id is a 404,
  but a 204 for what also ends by itself, such as a flash: it may have ended just now.
  Ending a singleton that isn't there, such as a test pattern, is a 204.
- What a `PUT` turns on, a `DELETE` ends. Its body has no `"enabled": false`.
  Settings that a `PATCH` changes may have an `enabled`, such as those of the silence scene.
- `Location` is in the answer when the new item has a `GET`, so also when a verb makes it:
  `POST /virtuals/{virtual_id}/duplicate`.

## Actions

First look for a thing that the action makes, changes or ends. "Pause" is a field
(`PATCH /playlist-player`), "clear the effect" is `DELETE …/effect`. When nothing fits, use
`POST /things/{thing_id}/verb`, or `POST /things/verb` for many at once. The last segment is a
verb, with its noun if it needs one: `activate`, `copy-effect`.

`POST /now-playing/pause` is an action although "pause" is a field elsewhere: LedFx only asks
another program's player, and that one says what came of it.

LedFx is a player, so it has more actions than a shop has. Bending each into a noun
("activations") would only hide what happens.

## Work that takes long

A request that waits for the network or for a person answers `202` with a job. The client reads
`GET /jobs/{job_id}` and hears its changes on the websocket. It can cancel the job if
`can_cancel` is true. Such a request may be named after its activity: `POST /discovery/wled`,
`POST /pairing`. `POST /system/update/install` ends LedFx once its job has succeeded, so the
answer to what came of it is in `GET /system/update` after the start.

Two kinds of request have no job:

- One question to one other computer, with an answer in a few seconds, is answered at once with
  `200`: `POST /devices/{device_id}/ping`, `POST /system/update/check`.
- What ends this LedFx answers `202` without one, as nobody could read the job afterwards:
  `POST /config/import`, `/config/reset`, `/system/restart` and `/system/shutdown`. A client sees
  the websocket close, and connects again.

## Before something is deleted

| Path | Answers | When |
|---|---|---|
| `GET …/usage` | What uses the item | Others share it. While something uses it `DELETE` is a 409. Two exceptions: a picture goes all the same, and a saved effect's own presets go with it |
| `GET …/removal` | What goes with the item, and what changes | `DELETE` takes those along |

A kind of thing has one of the two.

## Bodies and errors

- Requests are closed: an unknown key is a 422. Answers are open: they may gain fields.
- A list is a JSON array. LedFx has tens of things, not millions, so there are no pages. A list
  that has a state of its own, such as whether a search runs, is an object with `items`.
- A field that names another thing ends in `_id` or `_ids`. That holds for effects too: `effect_id`.
  `type` is for the kind of the thing itself: `{"type": "rainbow", "config": {…}}`. A preset is
  named by both, `type` and `preset_id`, as every effect type has a preset `reset`.
- A number with a unit ends in it: `duration_s`, `ramp_ms`, `size_px`. The settings in a `config`
  and in `/config` keep the names that they are stored by, such as `min_frequency`. Their unit is in
  their help and in their schema.
- Errors are RFC 9457 problems with a stable `type`. 404: there is no such thing. 409: it is not
  possible now, or with what is stored. 422: the request itself is wrong.

## Names in code

| | |
|---|---|
| `operationId` | `list_`, `get_`, `create_`, `update_` (PATCH), `replace_` (PUT), `delete_`, or the action's verb. Generated clients take their names from it |
| Websocket resource | The item, singular, in snake_case: `effect_draft` for `/effect-drafts` |
| Model | The item: `EffectDraft`, `EffectDraftCreate`, `EffectDraftUpdate` |

## After 3.0.0

These are additions:

- a new path, a new optional field in a request and a new field in an answer
- a new value where an answer has one of several, such as a state or a reason, and a new
  message on the websocket. Clients are told to expect them
- a new value that a request may have, and a wider limit

Renaming or removing a path, a field or a value is a break and needs an API v3. Where v2 has a bad
name by then, the good one is added beside it, and the old one is marked `deprecated`.

Refusing a value that never worked, such as a host that can't be one, is a fix and no break.

The settings in a `config` belong to the type of the effect, the device or the integration. They
aren't part of this promise: a release can add, rename or remove some, or change their limits. It
carries over what is stored, by a migration if it has to, and `GET /schemas` says what holds. The
names around them stay: `type`, `config`, and the fields beside them.

## Where the rules come from

Mostly from the guidelines of [Google](https://google.aip.dev/general),
[Azure](https://github.com/microsoft/api-guidelines/blob/vNext/azure/Guidelines.md) and
[Zalando](https://opensource.zalando.com/restful-api-guidelines/). LedFx departs from all three
in two points, on purpose:

- An action follows a slash, as at GitHub, Stripe and Spotify. Google and Azure have a colon
  there, and Zalando has no actions.
- A list is an array, not an object with the array in it. The object helps mainly with pages,
  which LedFx doesn't need.
