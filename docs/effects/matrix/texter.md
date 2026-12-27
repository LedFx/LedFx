# Texter

## Overview

Shows a text on a matrix. **Text effect** chooses how it moves:

| Text effect | What it does |
|---|---|
| Side scroll | Sends the text across the display |
| Spokes | The words turn around the middle with the sound, and come there one after another |
| Carousel | The words stand in a ring that turns. The one in front is the largest, those behind it are smaller and darker |
| Wave | Each word drifts, and turns and grows with the sound |
| Pulse | One word at a time, which grows with the bass |
| Fade | One word at a time, which fades out while the next one fades in |

## The Song That Plays

Write `{title}`, `{artist}` or `{album}` in **Text**, and the Texter shows those of the [song that plays](../../settings/now_playing.md), also as the mask of a [Blender](../../guide/effects.md#mix-effects-with-the-blender): `{artist} - {title}`. When nobody says the artist, the dash goes too, as do the brackets of `({album})` without an album, and when nothing plays, nothing of it shows. Words that you write yourself always stay.

## Words That Take Turns

In Carousel, Pulse and Fade the words come one after another:

- **Time per word** is how long each one stays: 1 is five seconds. The words change twice a second at most, and in Carousel once a second.
- **Extra movement** has the bass hurry the words along.
- A word that is wider than the display gets smaller until it fits. On a matrix of 16x16 or smaller a long word can get too small to read: Side scroll shows it best.
- In Pulse the word grows with the bass at once, and shrinks slowly. A slow beat makes it pulse, and a fast one keeps it large.
- With **Dim with the sound** the brightness follows the sound. In Carousel that goes for the words behind.

Before LedFx 3.0.0 these three looked the same as Wave. A light, scene or preset that has one of them keeps its settings, and shows what the name says now.

## Scroll Direction

Which way Side scroll moves the text: **Right to left**, as on a news ticker, or **Left to right**. Set **Scroll speed** to 0 to have the text stand still in the middle.

For a text that starts with a Hebrew or Arabic letter, choose **Left to right**: its first word then comes first, and its words stand from right to left. All other texts keep their words from left to right.

## Hebrew and Arabic

The fonts that come with LedFx have no Hebrew or Arabic letters yet, so such a text shows as boxes or not at all.
