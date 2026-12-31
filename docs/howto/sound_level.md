# See how loud the sound is

The **Audio** page shows how loud the sound is, under **What LedFx hears**, while a light is running an effect
that reacts to sound. Anything below the mark
counts as silence, and effects that follow the sound pause.

To keep an eye on it, use the **VuMeter** effect, under **Diagnostic**. It shows the volume
as it comes in, before LedFx evens it out. If you don't have a light to spare, add a
[dummy](../guide/try_without_lights.md) with 128 LEDs for it.

| Setting | What it is |
|---|---|
| **Color of silence** | Too quiet: below **Loudest sound that counts as silence** on the Audio page |
| **Color of the volume** | A good volume |
| **Color of too loud** | Louder than **Too loud from** |
| **Color of the peak marks** | The marks at the loudest and quietest moments, which slowly return |
| **Size of the peak marks**, **Fall speed of the peak marks** | How wide those marks are, and how fast they return |

Nothing moving at all? Then no sound is reaching LedFx: see
[Choose what LedFx listens to](../settings/audio.md). Red is only a warning: the sound is louder
than **Too loud from**. If the bar is full all the time, turn the source down, because sound that's
too loud gets distorted.
