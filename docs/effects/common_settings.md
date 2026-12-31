# Common Settings

Many effects share these settings. A light only shows the ones its effect uses, and some of
them are under **Advanced**.

## All

### Brightness

How bright this effect is. The light also has its own brightness, in its **Light settings**,
and **Brightness of all lights** is on the **Lights** page. All three combine.

### Frequency range

The part of the sound that the effect follows:

| Choice | Sounds |
|---|---|
| **Deep bass** | Up to 100 Hz, such as a kick drum |
| **Upper bass** | 100 to 250 Hz |
| **All of the bass** | Both of them |
| **Mids** | 250 to 3,000 Hz, such as voices |
| **Highs** | 3,000 to 10,000 Hz, such as cymbals |

### Background color

Mixed into the picture, and shown on its own where the effect draws nothing. Black means no
background. **Background brightness** makes it darker.

### Color speed

Moves the colors of the gradient along the light. At 0 they stay in place.

**Extra color speed with the bass**, under **Advanced**, moves them faster while the bass is
loud. It does nothing when **Color speed** is 0.

### When a track with a cover plays

Under **Advanced**, for effects with a gradient: whether they use the colors of the album cover. LedFx
has to know what's playing: see [Now playing](../settings/now_playing.md).

## Strips

- **Blur** blends neighboring LEDs into each other.
- **Turn around** starts the effect at the other end.
- **Mirror** shows the same thing on both halves of the light, from the middle outwards.

## Matrix

- **Rotate** turns the picture by quarter turns.
- **Flip horizontal** swaps left and right, and **Flip vertical** swaps top and bottom. Both are under
  **Advanced**.
- **Background mode**, under **Advanced**, sets where the background color shows. **Added to the
  picture** mixes it into everything. **Behind the picture** shows it only where the effect draws
  nothing.
- **Show a test pattern**, under **Advanced**, draws a white frame and a line from each corner. The
  red line starts at the top left. If it doesn't on your matrix, change
  [where the LEDs are](../guide/place_your_leds.md).

## Show the frame rate

Under **Advanced**: shows how many pictures a second LedFx draws for this light, and how long each one takes.
See [The frame rate of an effect](../troubleshoot/network.md#the-frame-rate-of-an-effect).
