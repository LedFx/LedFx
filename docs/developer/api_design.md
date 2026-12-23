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
   If an id works in two places of the API, both places name the same collection.
4. **Below another thing only what belongs to it.** Something that has an id of its own and can
   be without a parent is at the top, and refers to others by id (`virtual_id`). A draft of an
   effect is an example: it can be there before any effect is saved. Two levels of collections
   are enough.
5. **Two paths differ in more than one letter.** `/effect` next to `/effects` invites mistakes.
6. **A fixed word may stand where an id goes only if it can't be an id.** The ids that LedFx
   makes have a prefix (`vrt_…`), so `/virtuals/clear-effects` is safe.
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
- What a `PUT` turns on, a `DELETE` ends. There is no `"enabled": false`.
- `Location` is in the answer when the new item has a `GET`, so also when a verb makes it:
  `POST /virtuals/{virtual_id}/duplicate`.

## Actions

First look for a thing that the action makes, changes or ends. "Pause" is a field
(`PATCH /playlist-player`), "clear the effect" is `DELETE …/effect`. When nothing fits, use
`POST /things/{thing_id}/verb`, or `POST /things/verb` for many at once. The last segment is a
verb, with its noun if it needs one: `activate`, `copy-effect`.

LedFx is a player, so it has more actions than a shop has. Bending each into a noun
("activations") would only hide what happens.

## Work that takes long

A request that waits for the network or for a person answers `202` with a job. The client reads
`GET /jobs/{job_id}` and hears its changes on the websocket. It can cancel the job if
`can_cancel` is true. Such a request may be named after its activity: `POST /discovery/wled`,
`POST /pairing`.

Two kinds of request have no job:

- One question to one other computer, with an answer in a few seconds, is answered at once with
  `200`: `POST /devices/{device_id}/ping`, `GET /system/update`.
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
  Only what is an effect or a device itself has a `type`: `{"type": "rainbow", "config": {…}}`.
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

A new path, a new optional field in a request and a new field in an answer are additions. Renaming
or removing one is a break and needs an API v3. Where v2 has a bad name by then, the good one is
added beside it, and the old one is marked `deprecated`.

## Where the rules come from

| Rule | Google AIP | Microsoft Azure | Zalando | GitHub, Stripe, Spotify | LedFx |
|---|---|---|---|---|---|
| Collections plural | must (122) | must | must | yes | yes |
| Segments | camelCase | kebab-case preferred | kebab-case | mixed | kebab-case |
| Singletons | singular (156) | not looked at | a collection of one | Spotify: `/me/player` | singular |
| Actions | `POST …:verb` (136) | `POST …:verb` | none, only nouns | `POST …/verb` | `POST …/verb` |
| Own id: at the top | by hierarchy (122) | not looked at | yes (145) | mixed | yes |
| `PUT` replaces the whole | `PATCH` preferred (134) | `PUT` or `PATCH` | must | mixed | yes |
| Lists | object | object | object | GitHub: array | array |

Read on 2026-12-23: Google's [AIP-122](https://google.aip.dev/122),
[134](https://google.aip.dev/134), [136](https://google.aip.dev/136) and
[156](https://google.aip.dev/156), the
[Azure guidelines](https://github.com/microsoft/api-guidelines/blob/vNext/azure/Guidelines.md),
[Zalando's](https://opensource.zalando.com/restful-api-guidelines/), and the references of
[GitHub](https://docs.github.com/en/rest), [Stripe](https://docs.stripe.com/api) and
[Spotify](https://developer.spotify.com/documentation/web-api).

LedFx departs from all three guidelines in two points, on purpose. An action follows a slash, as at
GitHub, Stripe and Spotify, because v2 has had it so everywhere. A list is an array, because an object
helps mainly with pages, which LedFx doesn't need.
