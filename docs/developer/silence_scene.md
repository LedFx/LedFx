# What LedFx does in silence

When the sound stops for long enough, LedFx can start a scene, make the lights dark, or let go of
them. When the sound comes back, the lights go back to what they were doing. The code is
`SilenceSceneController` (`ledfx/silence_scene.py`). For people it is under
[Sound and silence](../settings/directing_audio.md#when-the-sound-stops).

This page also has [Lights off](#lights-off), as it shares much of the code.

## Settings

They are in `config.silence_scene`. v1 reads them with `GET /api/config` and changes them with
`PUT /api/config`, v2 with `GET` and `PATCH /config`:

| v1 | v2 | |
|---|---|---|
| `enabled` | `enabled` | Off by default |
| `timeout_seconds` | `timeout_s` | How long it has to be silent: 5 seconds by default, or any number from 0 on, in v2 up to 86400 |
| `scene_id` | `action` | What happens then |

```json
{
  "silence_scene": {
    "enabled": true,
    "timeout_s": 5.0,
    "action": {"type": "scene", "scene_id": "scn_5h2k9w7qxc"}
  }
}
```

The other two actions are `{"type": "dark"}` and `{"type": "let_go"}`. In v1, `scene_id: null` means
dark. v1 doesn't know `let_go`: it shows `null` then, too. Sending that back changes nothing, and a
scene chosen in v1 replaces `let_go`.

Deleting the chosen scene switches `enabled` off. Otherwise the lights would go dark, which
nobody asked for.

What happens now is in `silence_scene` of [`GET /api/info`](../apis/api.md), and of v2's
`GET /system`. v1's events `silence_scene_entered` and `silence_scene_exited` come for all three
actions, and have no fields.

## What counts as silence

Two things say whether it is silent:

- **The volume.** LedFx smooths it. It is silent at `audio.min_volume` or below. That is the
  setting that effects go by, so don't add a second threshold.
- **The source.** A Sendspin server says that it paused or that its stream ended. A connection that is
  lost, a server that sends nothing any more, and a Sendspin or Snapcast server that can't be opened
  are silence, too. While the source says so, the volume doesn't count. When it plays again, it
  only takes that back, and the volume decides.

Before LedFx has heard anything, and after a change of the input, it is not known: `audio_silent` is
`null`. That stops a timeout, but doesn't end what the silence began. So a new input alone
neither darkens the lights nor lights them.

While `enabled` is on, the controller listens to the audio, so the stream stays open without an
effect that needs it.

## What happens

1. The silence begins, and the timeout starts. Sound stops it.
2. The controller notes what every virtual runs and where the playlist is, and writes that to the
   [recovery journal](#recovery-journal). Nothing changes before the journal is on the disk. If it
   can't be written, nothing happens at all.
3. It pauses the playlist, and starts the scene or clears every effect. Neither is stored: the
   virtuals' own effects stay in `config.json`.
4. With the sound, the virtuals and the playlist come back. The playlist goes on in the middle of its
   item, and doesn't start that item's scene again.

`let_go` changes no effect, so it needs no journal.

Changing the action or switching `enabled` off brings everything back first. After a change of the
action, a new timeout starts if it is still silent.

### When somebody does something meanwhile

What somebody does with a scene, an effect or a playlist wins. During the timeout, it ends that:
LedFx then does nothing until the sound has been back. Later, the controller gives up what was to come
back, and the lights stay as they are now, also when the sound is back. Two things are different:

- A skip in the playlist doesn't end the timeout. Later, the playlist goes on from there, and the
  virtuals that the new item's scene leaves alone come back.
- In the dark, an effect concerns its virtual alone: see [Staying dark](#staying-dark).

:::{warning}
The controller hears of this by events such as `EFFECT_SET` and `SCENE_ACTIVATED`. What LedFx starts
by itself, such as the next item of a playlist or the colors of a cover, has to run in
`events.automated()`. Without that it counts as somebody's wish, and ends the silence.
:::

## Staying dark

With the action `dark`, the lights stay black until the sound is back or somebody starts a scene or a
playlist.

Many lights show something of their own when no frame comes: a WLED after 2.5 s, unless its owner
set another timeout. For those, `Device.stays_black` is false. LedFx keeps their output open and
sends them black again every `RESEND_S` (`ledfx/keep_sending.py`), which is shorter than any timeout
of 0.3 s or more. That goes for every kind of device whose packets a WLED may receive, such as DDP
or Art-Net, as LedFx can't tell. The other kinds stay black by themselves, so LedFx closes them. A
new kind of device has to say which it is.

A light that was off before the silence stays off.

An effect that somebody sets, changes or clears concerns its virtual alone. The others stay dark, and
come back with the sound. That virtual leaves the journal, so it then stays as it was left. If its
effect is cleared again, its light goes dark again. A temporary effect changes nothing that comes back.

A color pad lights no light by itself in the dark. A light without an effect shows the pad that is on
once the sound is back.

LedFx's pause (`sending_paused` in v2) keeps the lights black in the same way while
`flush_on_deactivate` is on.

## Letting go of the lights

With the action `let_go`, LedFx stops sending. Another program, or the light itself, lights it until the
sound is back. What the light does then depends on its kind (`Device.keeps_last_frame`):

- WLED, UDP Realtime, Hue, Govee and Twinkly go back to what they do by themselves, with no black
  frame before. A UDP receiver told to wait for ever (a timeout of 255) doesn't, and gets one.
- LIFX and Zengge are turned off and a Launchpad goes blank, as whenever LedFx closes them. They
  don't get back what they showed before LedFx.
- Every other kind gets one black frame, or would keep its last one. A WLED added as a DDP, E1.31 or
  Art-Net device is one of these, as LedFx can't tell that it is a WLED: it is black for the few
  seconds until its own effect returns.

The effects and the previews go on, and the playlist waits. `Device.let_go` closes the output of a
device that stays in use. `DeviceManager.let_go` does it for all, also for one added meanwhile. A
test pattern still shows.

The lights come back at once when somebody wants to see something: an effect, a scene or a playlist,
a virtual that is switched on, a flash, a forced color, a color pad, an effect that is tried in the
editor, or a DMX wash that changes to something lit. The last five call `VirtualManager.ask_for_light()`,
and so must anything new of that kind. A cleared effect, a deleted virtual, another brightness and LedFx's
pause ask for no light, so they don't bring the lights back. Neither does what nobody did, such as the
end of a temporary effect.

The playlist then stays paused, except after a skip. The lights stay on until the next silence.
`silence_scene.lights_let_go` in v2's `GET /system` says whether they are let go now.

It is not stored that the lights are let go. After a restart in the silence they come on until the
timeout is over.

## Lights off

`lights_off` in v2's `GET` and `PATCH /system`, and Home Assistant's switch "Lights", turn the lights
off: `DeviceManager.set_lights_off`. It is no part of the silence, and wins over it:

- Every light that LedFx lights, or comes to light meanwhile, is sent black in place of its frames
  (`Device.show_black`), and again every `RESEND_S`. A light that LedFx doesn't use stays as it is: it
  may light somebody's room. One that may still show the last picture that LedFx sent
  (`Device.may_show_the_last_frame`) is opened for one black frame.
- Effects, playlists, triggers and the previews go on. Nothing that starts turns the lights on. Only
  a test pattern shows.
- Lights that the silence let go of go black too, and are let go again afterwards if the silence
  lasts. After a silence that turned them dark, they stay dark until the sound is back.
- While the sending is paused too, the lights show the last picture from before the pause once they
  are on.
- It is not saved: after a restart the lights are on.

v1 neither shows nor changes it.

## Recovery journal

The effects of a silence scene aren't stored, but a crash in the silence would lose what ran only for
the moment, and where the playlist was. So the controller writes that to
`silence_scene_recovery.json` in the configuration folder, and deletes the file only once
everything is back. A shutdown in the silence leaves it there too, for the next start.

`SilenceRecoverySnapshot` and `PlaylistRecoveryCheckpoint` (`ledfx/playlists.py`) are its form.
When you change it:

- A field that you add is missing in the journals that are there, so it has to be optional.
- The journal has ids of virtuals and scenes, and types and settings of effects. A migration of
  `config.json` that renames those has to change the journal too: see
  `ConfigStore._migrate_silence_recovery`.

A thread of its own writes it, as a busy disk can take seconds. Until the write is done, the sound or
somebody's action still calls everything off, as during the timeout.

### At the start of LedFx

| The journal | What LedFx does |
|---|---|
| isn't there, or is marked as cancelled | Starts as usual |
| can be read | Brings back what it says. The startup scene and playlist don't start, as they would replace that |
| can be read, but something didn't come back | The same, and tries again at the next change between sound and silence. Until then no new silence action starts |
| is damaged, or of another version | Leaves the file alone, and logs an error. The startup scene and playlist don't start, and the silence changes nothing in this run. That is so at each start until somebody deletes the file |

A virtual or a playlist that was deleted, and an effect that this version refuses, count as back.
Otherwise the journal would block the silence for good.
