# Common Settings

Many effects share these settings. A light shows only those that its effect uses, and some of
them are under **Advanced**.

## All

### Brightness

How bright this effect is. The light has a brightness of its own too, in its **Light settings**,
and **Brightness of all lights** is on the **Lights** page. All three count together.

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

Is mixed into the picture, and shows alone where the effect draws nothing. Black is no
background. **Background brightness** makes it darker.

### Color speed

Moves the colors of the gradient along the light. At 0 they stay in place.

**Extra color speed with the bass**, under **Advanced**, moves them faster while the bass is
loud. It does nothing while **Color speed** is 0.

### When a track with a cover plays

Under **Advanced**, for effects with a gradient: whether they take the colors of the cover. LedFx
has to know what plays: see [Now Playing](../settings/now_playing.md).

## Strips

- **Blur** lets LEDs beside each other run into one another.
- **Turn around** starts the effect at the other end.
- **Mirror** shows the same on both halves of the light, from the middle outwards.

## Matrix

- **Rotate** turns the picture by quarter turns.
- **Flip horizontal** swaps left and right, and **Flip vertical** top and bottom. Both are under
  **Advanced**.
- **Background mode**, under **Advanced**, is where the background color shows. **Added to the
  picture** mixes it into everything. **Behind the picture** shows it only where the effect draws
  nothing.
- **Show a test pattern**, under **Advanced**, draws a white frame, and a line from each corner. The
  red one starts at the top left. If it doesn't on your matrix, change
  [where the LEDs are](../howto/mapping.md). **GIF Player** and **Keybeat2d** don't draw it, so use
  another effect for this.

## Show the frame rate

Under **Advanced**: how many pictures a second LedFx draws for this light, and how long one takes.
See [The frame rate of an effect](../troubleshoot/network.md#the-frame-rate-of-an-effect).
