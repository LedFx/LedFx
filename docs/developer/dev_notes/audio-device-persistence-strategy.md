# Audio device selection and recovery

LedFx has one audio stream, and one input that somebody chose for it. The input can be unplugged,
get another number, or refuse to open. This page says how LedFx finds the chosen one again, and what
it listens to meanwhile. The code is `AudioInputSource` in `ledfx/effects/audio.py`. The core and the
API reach it through `AudioService` (`ledfx/audio_service.py`).

## What is stored

`config.audio` has three things about the input:

| Setting | What it is |
|---|---|
| `audio_device_name` | The choice: `"<host API>: <name>"`, such as `"ALSA: USB Audio: - (hw:2,0)"` |
| `audio_device_id` | The choice, for clients of v2. It tells inputs with the same name apart. v1 doesn't show it |
| `audio_device` | The index that LedFx goes by now, maybe that of a stand-in |

PortAudio numbers its devices afresh each time it starts, so an index alone says nothing for long.
A Sendspin or Snapcast server's or a browser's index moves too when one before it is removed, and
LedFx doesn't store the new one at once. Read the index with `index_now()`, which goes by its name.

The id is worked out from the name (`ledfx/audio_inputs.py`). An ALSA name ends with the number of the
card, which moves too, so LedFx leaves it out of the id and when it compares names.

The name changes only when somebody chooses an input. So does the id, but for corrections when equal
cards come or go. Code that opens another input for a while stores its index alone, with
`_update_device_config()`. `_last_device_name` and `_last_active` are about the stream that was open
last. They can be a stand-in's, so they are no choice either.

With no name stored, LedFx opens the [default input](#a-stand-in), or the stored index in a
config that has only that. The input that opens then becomes the choice.

## Choosing an input

Index, name and id belong together. There are two ways that store all three:

- `AudioService.select_device(index)`, for `PUT /api/audio/devices` and Home Assistant.
- `Settings.update()` (`ledfx/settings.py`), for `PUT /api/config` and v2's `PATCH /config`. v2 looks
  the input up by its id first.

The source then changes over as a stream change, in turn with the others, and maybe on another
thread. What it works out goes back into the shared config with
`AudioService.write_back_audio_config()`, which drops it when a newer choice has been stored
since. Don't write `config.audio` from the source in any other way.

## Finding it again

`_resolve_device_from_name()` looks for the chosen input when the source starts and at each change of
the audio settings, and `recover_device_after_list_change()` when the devices change.
`find_stored_input()` takes, of the inputs with the stored name, the one with the id, or else the one
with the index, or else the first. If none has the name, it takes one whose name contains it, as a
host API can cut names short.

A config from another system finds nothing: Windows and Linux have other host APIs.

### A stand-in

If the chosen input isn't there, LedFx listens to the default one (`default_device_index()`): what
the computer plays, where the system offers that as an input, or else the system's default input, or
else the first in the list. The choice stays stored.

LedFx goes back to the chosen input when the list of devices changes, when somebody chooses it again,
and at the next start. It doesn't look for it by itself while the stand-in is open, and a change of
another setting, such as the minimum volume, leaves the stand-in and its index as they are.

A Sendspin or Snapcast server never gets a stand-in, not even one with a similar name. People would
not notice that LedFx had switched to a microphone. LedFx sends `audio_source_error` instead, and
counts it as [silence](../silence_scene.md).

### When the devices change

audio-hotplug tells the core, and on Linux `PipeWireWatch` does when PipeWire has restarted. PortAudio
looks at the devices only as it starts, so LedFx closes its stream, restarts PortAudio, and finds the
chosen input in the new list. It opens the stream if that was open before, or if something wants
sound: an effect may have waited for an input.

## Opening it

`_activate_inner()` opens a system input in up to three steps:

1. It opens the input.
2. If that fails, it restarts PortAudio, [finds the input again](#finding-it-again), and tries once
   more.
3. If that fails too, it restarts PortAudio again, and opens the stand-in.

The restart is there because PortAudio itself can be in a bad state. On a Windows computer with many
devices, some of them (a headset's virtual output and Bluetooth hands-free inputs, through WDM-KS)
disturbed PortAudio as it listed them. From then on a WASAPI input that worked failed to open, with
an error of WDM-KS. After a restart of PortAudio it opened, with no wait in between. The second
restart is there because the failed try can bring the bad state back.

If nothing opens, the next effect that starts tries again, and so does the next change of the
settings. `input_problem()` says why in words for people.

:::{warning}
A restart of PortAudio ends every stream of the process. Only `restart_portaudio()` may do it, off
the loop, after the source has closed its own stream. The indexes from before are worth nothing then:
read the devices again.
:::

A stream can also open well and stop sending later. `StallWatch` (`ledfx/stall_watch.py`) notices that
and opens it again. After a stall, only the very same input will do, and there is no stand-in but one
that was open already: the input often drops off the list for a moment, and LedFx would stay on
another one. The [threading model](../threading_model.md) has the details, and those of the order of
stream changes.
