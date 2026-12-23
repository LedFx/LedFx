# Silence Scene Recovery

Silence-scene handling is backend-only and disabled by default. Configure it in
`config.json` or through `PUT /api/config`:

```json
{
  "silence_scene": {
    "enabled": true,
    "scene_id": "quiet-room",
    "timeout_seconds": 5.0
  }
}
```

`scene_id` is a scene key from `scenes`; it may be `null` while the feature is
disabled or when no silence scene is selected. With the feature enabled and no
scene selected, the timeout still applies: all virtual effects are cleared and
the virtuals are deactivated, and the lights stay dark (see below). `timeout_seconds` must be finite and non-negative.
The existing filtered audio volume and `audio.min_volume` are the only acoustic
threshold: values strictly greater than the threshold are active, and values at
or below it are silent. Missing measurements remain unknown until a sample or
source lifecycle event arrives.

`GET /api/config` includes the typed settings. `GET /api/info` includes a
`silence_scene` status object with enabled state, selected scene, timeout,
current audio classification, pending timeout, active override, restoration,
and recovery-journal status. When no scene is selected, each virtual emits its
normal final zero-pixel visualization frame before deactivation.
WebSocket clients may subscribe to `silence_scene_entered` and
`silence_scene_exited`. These are signal-only events; clients can fetch current
status or virtual configuration as needed.

## Runtime Behavior

A continuous silent classification starts one monotonic timeout. Activity cancels
the pending timeout and restores the captured state immediately if an override
is active. Sendspin stream end, pause metadata, mute, established-connection
loss, and audio watchdog timeout feed the same controller. An established
Sendspin connection with no active stream is silent; stream start or reconnection
does not claim activity. Classification remains unknown until measured volume is
available, and the first received chunk also clears idle silence if a stream-start
notification was missed. Source initialization and device changes alone do not
count as silence.

Before changing runtime state, the controller captures every virtual's actual
active effect type/configuration and active state, plus playlist runtime state.
When a scene is selected, it uses the normal scene manager/action implementation
with persistence disabled, so `activate`, `forceblack`, `stop`, and `ignore`
retain their usual meaning without writing temporary effects to virtual
configuration. With no scene selected, it clears effects and deactivates all
virtuals instead. Activity restores the captured virtual and playlist state in
either mode.

Playlist recovery captures the playlist ID, current position, shuffle order,
runtime-resolved items, runtime mode/timing overrides, sampled duration, and
remaining time. Playlist progression is paused during the override and resumes
without reactivating the current playlist scene.

## Settings in v2

v2's `GET` and `PATCH /config` have one `action` in the place of `scene_id`, and
`timeout_s` in the place of `timeout_seconds`:

```json
{
  "silence_scene": {
    "enabled": true,
    "timeout_s": 5.0,
    "action": {"type": "scene", "scene_id": "scn_5h2k9w7qxc"}
  }
}
```

The other two are `{"type": "dark"}`, which is no scene in v1, and
`{"type": "let_go"}`, which v1 doesn't have. A `PATCH` replaces `action` as a
whole. Switching `enabled` off keeps it, but deleting the chosen scene switches
`enabled` off and leaves `dark`.

`config.json` keeps `scene_id`, with `let_go` beside it for v2 alone. While
LedFx is to let go of the lights, v1 shows `scene_id: null`, as for dark. Sending
that back changes nothing; a scene chosen in v1 replaces `let_go`.

## Staying Dark

With the action `dark`, the lights stay black until the sound is back or somebody
starts a scene or a playlist. Many go back to something of their own when no frame comes: a WLED
after 2.5 s, unless its owner set another timeout. LedFx keeps these on and sends
them black every 0.25 s (`ledfx/keep_sending.py`), which beats any timeout of 0.3 s
or more: WLED, UDP Realtime with a timeout, DDP, E1.31, Art-Net, Open Pixel Control,
OSC, Adalight, Hue, Govee and Twinkly. The other kinds stay black by themselves
(`Device.stays_black`), so LedFx closes them. A light that was off before the silence
stays off.

An effect that somebody sets, changes or clears concerns its virtual alone: the other
lights stay dark, and what they showed comes back with the sound, the playlist too.
That virtual leaves the recovery journal, so it then stays as it was left. Cleared
again in the silence, its light goes dark again. A temporary effect changes nothing
that comes back.

A colour pad lights no light by itself in the dark. A light without an effect shows
the pad that is on once the sound is back.

LedFx's pause (`sending_paused` in v2) does the same while "Deactivate to black" is on. A scene's black light
(`forceblack`) runs a black effect, which sends frames anyway. A light whose effect is
cleared (`stop`) or that is switched off is given up, for something else to light it.

## Letting Go of the Lights

With the action `let_go`, LedFx stops sending after the timeout in place of
activating a scene. Another program, or the light itself, lights it until the sound
is back:

- WLED, UDP Realtime, Hue, Govee and Twinkly go back to what they do by
  themselves, with no black frame before. A UDP receiver told to wait for ever
  (a timeout of 255) doesn't, and gets one.
- LIFX and Zengge are turned off and a Launchpad goes blank, as whenever LedFx
  closes them. They don't get back what they showed before LedFx.
- Every other kind gets one black frame, or would keep its last one. A WLED added
  as a DDP, E1.31 or Art-Net device is one of these, as LedFx can't tell that it
  is a WLED: it is black for the few seconds until its own effect returns.

The effects and the previews go on, and the active playlist waits. Nothing has to
be restored, so there is no recovery journal. `Device.let_go` closes the output of
a device that stays in use; `DeviceManager` does it for all, also for one added
meanwhile. A test pattern still shows on a light that is let go.

An effect, a scene or a playlist that somebody starts takes all lights back at
once, through v1, v2 or an integration. So do a virtual that is switched on, a
flash, a forced colour, a venue's colour pad, and a DMX wash that changes to
something lit (a desk that goes on sending the same wash doesn't count). What
nobody does takes nothing back: the end of a temporary effect, or the playlist's
own steps. Neither do a change of the brightness, LedFx's pause, a cleared effect
and a deleted device or virtual: they show once the lights are back.

As after a silence scene, the playlist then stays paused, except after a skip. The
lights stay taken until the next silence. `lights_let_go` in v2's `GET /system`
says whether they are let go now.

After a restart in the silence, the lights come on until the timeout is over.

## Lights Off

`lights_off` in v2's `GET` and `PATCH /system`, and Home Assistant's switch "Lights",
turn the lights off: `DeviceManager.set_lights_off`. It is no part of the silence, and
wins over it:

- Every light that LedFx lights is sent black in place of its frames
  (`Device.show_black`), and black again every quarter of a second in case nothing is
  drawn. So is one that it comes to light meanwhile. A light that LedFx doesn't use
  stays as it is: it may be somebody's lamp. One that may still show the last picture
  that LedFx sent (`Device.may_show_the_last_frame`) is opened for one black frame.
- Effects, playlists, triggers and the previews go on. Nothing that starts turns the
  lights on; only a test pattern shows.
- Lights that the silence let go of go black too, and are let go again afterwards if
  the silence lasts. After a silence that turned them dark, they stay dark until the
  sound is back.
- While the sending is paused too, the lights show the last picture from before the
  pause once they are on.
- It is not saved: after a restart the lights are on.

v1 neither shows nor changes it.

## Recovery Journal

The controller writes `silence_scene_recovery.json` in the configuration
directory before changing runtime effects. Version 1 contains:

- `version`, `phase` (`active`, or `cancelled` once a user operation superseded
  the override), and `silence_scene_id`.
- `virtuals`: virtual ID to `active`, `effect_type`, and `effect_config` values.
- `playlist`: an `active` flag and, when active, the playlist checkpoint fields
  listed above.

Writes use a same-directory temporary file, file `fsync`, atomic replacement,
and directory `fsync` where supported. A thread of its own does this, so a busy
disk doesn't hold up LedFx. Nothing changes before the write is done: until then
the sound, a user operation or a stop still calls the silence scene off, as
during its timeout. After the silence, everything is back before the journal is
deleted. A missing/unwritable journal prevents the silence override. The journal
remains through shutdown and is removed only after
all available virtual and playlist state has been restored. Deleted virtuals
require no further restoration; a failed playlist restoration keeps recovery
incomplete. Startup distinguishes no journal, successful recovery, incomplete
recovery, and failed journal reads/validation. A valid but incomplete journal is
retained and retried on a later activity change; it blocks a new silence
override. Corrupt, unreadable, and unsupported-version journals are preserved
with an actionable error, and automatic silence overrides remain disabled for
that run. LedFx continues starting, but skips configured startup scene and
playlist activation so neither can overwrite the unresolved operational state.
The normal configured runtime remains available for manual operation and
diagnosis. A missing journal keeps normal startup behavior unchanged. After
successful recovery, normal silence monitoring starts even if the source is
still silent, while the restored journal-free state is eligible for a new
silence timeout.

A deliberate scene/effect/playlist operation supersedes the temporary override
and invalidates its journal, except for an effect while the lights are dark (see
"Staying Dark"). After a skip to the next or previous playlist item,
the playlist goes on from there, unless it was paused before the silence, and
the virtuals that the new item's scene leaves alone are restored. A skip during
the timeout doesn't stop the timeout. Disabling the feature or changing/deleting
the selected silence scene restores the prior state first. Runtime status is not
written to `config.json`.

## Frontend Follow-up

The frontend implementation belongs in a separate PR. Its configuration UI
should expose the existing `silence_scene` settings:

- `enabled`: toggle, default off.
- `scene_id`: optional scene selection. `null` means clear effects and
  deactivate all virtuals after the timeout.
- `timeout_seconds`: non-negative duration, default 5 seconds.

Do not add a second audio threshold control. Silence classification uses the
existing filtered volume and `audio.min_volume` setting. Save settings through
`PUT /api/config`.

For live status, read `silence_scene` from `GET /api/info`. It contains
`enabled`, `scene_id`, `timeout_seconds`, `audio_silent`, `timeout_pending`,
`silence_scene_active`, `restoring`, `state`, `reason`, and `recovery_pending`.

Subscribe to `silence_scene_entered` and `silence_scene_exited`. These are
signal-only events containing only `event_type`; do not expect a status payload.
On either event, refetch `/api/info` and `/api/virtuals` so virtual active/effect
state and matrix layout/configuration are authoritative. Also refresh playlist
runtime state with `PUT /api/playlists` and `{"action":"state"}` so playlist
widgets reflect the pause or resumed checkpoint. Refetch playlist definitions
with `GET /api/playlists` only if the UI needs them. Do not rely on
`scene_activated` for this refresh: it is a separate named-scene notification.
