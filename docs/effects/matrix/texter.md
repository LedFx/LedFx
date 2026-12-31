# Texter

## Overview

Shows text on a matrix. **Text effect** sets how it moves:

| Text effect | What it does |
|---|---|
| Side scroll | Scrolls the text across the display |
| Spokes | The words turn around the middle with the sound, appearing one after another |
| Carousel | The words sit in a turning ring. The one in front is the largest, and those behind it are smaller and darker |
| Wave | Each word drifts, and turns and grows with the sound |
| Pulse | One word at a time, growing with the bass |
| Fade | One word at a time, fading out as the next one fades in |

## The Song That's Playing

Type `{title}`, `{artist}` or `{album}` in **Text**, and Texter shows them for the [song that's playing](../../settings/now_playing.md), even when it's the mask of a [Blender](../../guide/effects.md#mix-effects-with-the-blender): `{artist} - {title}`. If the artist isn't known, the dash disappears too, as do the brackets in `({album})` when there's no album, and when nothing is playing, none of it shows. Words you type yourself always stay.

## Words That Take Turns

In Carousel, Pulse and Fade, the words appear one after another:

- **Time per word** is how long each one stays: 1 is five seconds. The words change at most twice a second, or once a second in Carousel.
- **Extra movement** makes the bass hurry the words along.
- A word that is wider than the display shrinks until it fits. On a 16x16 matrix or smaller, a long word can become too small to read: Side scroll shows it best.
- In Pulse, the word grows instantly with the bass and shrinks slowly. A slow beat makes it pulse, and a fast one keeps it large.
- With **Dim with the sound**, the brightness follows the sound. In Carousel, that applies to the words at the back.

Before LedFx 3.0.0, these three looked the same as Wave. A light, scene or preset that uses one of them keeps its settings, and now looks the way its name says.

## Scroll Direction

Which way Side scroll moves the text: **Right to left**, as on a news ticker, or **Left to right**. Set **Scroll speed** to 0 to make the text stand still in the middle.

For text that starts with a Hebrew or Arabic letter, choose **Left to right**: its first word then comes first, and its words run from right to left. All other text keeps its words in left-to-right order.

## Hebrew and Arabic

The fonts that come with LedFx don't include Hebrew or Arabic letters yet, so such text shows as boxes, or not at all.
