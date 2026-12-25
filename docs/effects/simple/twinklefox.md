# Twinklefox

## Overview

Pixels light up and fade out one by one, each in its own time, and sound makes more of them light up, faster.

It is written after the TwinkleFox and TwinkleCat effects of FastLED and WLED, which don't react to sound.

![Four presets over 10 seconds, with a beat from the fifth second](../../_static/effects/simple/twinklefox/presets.png)

Each column is a pixel and time runs down. The beat starts halfway. From left to right: the standard settings, Twinklecat, Calm Twinklefox and Christmas Lights.

## Settings

### Speed

How fast each pixel lights up and fades. A twinkle takes up to 33 seconds at 0, up to 4 seconds at 0.5 and up to half a second at 1. Each one gets a random speed, from that down to a third of the time.

### Brightest moment

When in a twinkle the pixel is brightest. At 33% it lights up quickly and fades slowly, like TwinkleFox. At 0 it flashes on and then fades out, like TwinkleCat. At 100% it fades in and goes out at once.

### Density

The share of the pixels that is lit when there is no sound.

### Frequency range

The part of the sound that the twinkles react to.

### Speed reactivity

How much sound speeds the twinkles up. At 0 it doesn't.

### Density reactivity

How much sound adds to the number of lit pixels. At 0 it adds none. At 100% the loudest sound lights every pixel.

### Gradient

Each twinkle takes a random color from the gradient. **Less of the middle colors** favors the colors at both ends of the gradient: switch it off to use all of them equally.

## Presets

| Preset           | Brightest moment | Reacts to sound | Colors                              |
|------------------|------------------|-----------------|-------------------------------------|
| Twinklecat       | 0%         | Yes             | Standard                            |
| Calm Twinklefox  | 33%        | No              | Standard                            |
| Calm Twinklecat  | 0%         | No              | Standard                            |
| Christmas Lights | 33%        | Yes             | Red, orange, green, amber and blue  |
