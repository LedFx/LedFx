# Architecture

How LedFx works inside, for those who change it. Where things are in the code, and how an effect and a
device are written, is in [AGENTS.md](https://github.com/LedFx/LedFx/blob/main/AGENTS.md): coding agents
read that file too.

## The parts

| Part | Where | What it does |
|---|---|---|
| Core | `LedFxCore` in `ledfx/core.py` | Starts and stops everything else, and has the event loop |
| Config | `ConfigStore` in `ledfx/configuration/store.py` | The settings, their migrations, and `config.json` |
| Audio | `AudioAnalysisSource` in `ledfx/effects/audio.py` | Hears the music and finds beats, notes and loudness in it |
| Virtuals | `ledfx/virtuals.py` | A light as people see it: it runs an effect, and spreads the pixels over devices by its segments |
| Effects | `ledfx/effects/` | Make the pixels of a frame |
| Devices | `ledfx/devices/` | Send the pixels to the hardware |
| Integrations | `ledfx/integrations/` | MQTT, QLC+, Spotify and others |
| API | `ledfx/api/v2/`, and API v1 in `ledfx/api/` | HTTP and websockets, for the web page and other programs |
| Events | `ledfx/events.py` | Tell the parts and the clients what has changed |

When LedFx starts, it makes the devices, then the virtuals with their effects, then the integrations, and
only then opens the HTTP server. After that it starts the startup scene and playlist, if there are any.
`LedFxCore.async_start` has the whole order. The sound input opens with the first effect that needs it,
and closes when none does any more.

## From sound to light

One thread hears the sound. One draws all lights, or two while one can't keep up, on one beat of 60 a second
that the sound gives: each light at every beat, at every second one, and so on, or also halfway between two.

```mermaid
sequenceDiagram
    participant Audio as AudioAnalysisSource
    participant Effect
    participant Virtual
    participant Device

    loop Each block of sound, on the audio thread
        Audio->>Audio: Analyse the block
        Audio->>Effect: audio_data_updated(data)
        Effect->>Effect: Keep what it needs
        Audio->>Virtual: The beat, once all effects have heard the block
    end
    loop Each frame of a light, on the drawing thread
        Virtual->>Effect: render()
        Effect-->>Virtual: Pixels, flipped, mirrored and blurred as set
        Virtual->>Virtual: Blend with the effect that fades out, and dim
        Virtual->>Device: update_pixels(), the pixels of its segments
        Device->>Device: flush(), send the frame
    end
```

- **An effect** gets its settings in `config_updated`, where it doesn't know yet how many pixels it has.
  `on_activate(pixel_count)` tells it.
- **An effect for a strip** writes to `self.pixels` in `render`.
- **An effect for a matrix** (`Twod`) draws a picture with Pillow in `draw`, into `self.matrix`. What
  depends on the size of the matrix belongs in `do_once`, which runs before the first frame and after
  each change of the settings.
- **A time-based effect** (`TemporalEffect`) changes in steps of its own: `effect_loop`, also on the
  drawing thread.
- **Several virtuals can share a device.** Each writes its own pixels into the device's frame, and only
  one of them, the device's `priority_virtual`, sends it.
- **A device whose sends can wait**, such as one on a serial port, sends from a thread of its own.

Which thread may do what is in the [threading model](threading_model.md).

## Previews

The pictures of the lights on the web page come from the `PreviewSampler` in `ledfx/preview.py`. It
makes two things: the binary frames of API v2's websocket, for each client in the size and at the rate
it asked for, and API v1's `visualisation_update` events, by the `visualisation_*` settings.

- After a frame, the virtual asks the sampler whether anybody could want it, and the same for the frame
  that the device sent. Only then is the frame copied, and the copy submitted, from the drawing thread.
- The sampler keeps only the newest frame for each stream. Older ones that were not sent yet are
  dropped.
- A tick on the event loop takes the frames that are due. The schedule advances on a fixed grid, so a
  light whose frames come unevenly still has an even preview, and one that was idle gets no burst of old
  frames. Only that tick creates timers.
- An event is encoded in the tick. The frames for API v2 can be large, so one thread makes them.
- If a frame fails to encode, the others still go out. The failure is logged at most once a second for
  each type of exception, with a count of the failures in between.
- The settings `preview_max_fps`, `visualisation_fps`, `visualisation_maxlen`, `ui_brightness_boost`
  and `transmission_mode` are read each time, so changing them needs no restart.
- Deleting a virtual or device drops its waiting frame. Those who watch it stay, as it can come back with
  the same id.
- A draft, an effect that is being made before it is on a light, is a third kind of source. Only API v2
  shows it, never an event. Its id is not used again, so `forget` also ends its watchers.
- The raw `virtual_update` and `device_update` events are built only when a listener has subscribed to
  them.
