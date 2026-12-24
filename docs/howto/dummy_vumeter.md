# See how loud the sound is

The **Audio** page shows how loud it is, under **What LedFx hears**. Up to the mark it
counts as silence, and effects that follow the sound rest.

To keep an eye on it, use the effect **VuMeter**, from **Diagnostic**. It shows the volume
as it comes in, before LedFx evens it out. If you have no light to spare, add a
[dummy](dummy_matrix.md) with 128 LEDs for it.

| Setting | What it is |
|---|---|
| **Color min** | Too quiet: below **Loudest sound that counts as silence** on the Audio page |
| **Color mid** | A good volume |
| **Color max** | Louder than **Max volume** |
| **Color peak** | The marks at the loudest and the quietest moment, which slowly come back |
| **Size of the peak marks (%)**, **Peak decay** | How wide those marks are, and how fast they come back |

Nothing moves at all? Then LedFx hears nothing: see
[Sound and silence](../settings/directing_audio.md). Red is only a warning: the sound is louder
than **Max volume**. If the bar is full all the time, turn the source down, as a sound that
is too loud gets distorted.
