# Twinklefox

LEDs light up and fade out one by one, each at its own pace. Sound makes more of them light up, and
faster.

It's modeled on the Twinklefox and Twinklecat effects in
[WLED](https://kno.wled.ge/features/effects/), which don't follow sound.

![Four presets over 10 seconds, with a beat from the fifth second](../../_static/effects/simple/twinklefox/presets.png)

Each column is an LED, and time runs downward. The beat starts halfway. From left to right: **Default**,
**Twinklecat**, **Calm Twinklefox** and **Christmas Lights**.

## Settings

- **Speed** is how fast each LED lights up and fades: from half a minute at the slowest to half a second at
  the fastest. No two LEDs have the same speed: some take only a third of that time.
- **Brightest moment** is the point in its twinkle when an LED is brightest. At the lowest setting, it flashes on
  and then fades out. At the highest, it fades in and then goes out at once.
- **Density** is the share of the LEDs that are lit in silence.
- **Speed reactivity** and **Density reactivity** are how much the sound adds to each. With both at 0
  the light doesn't follow the sound.
- **Gradient** holds the colors, and each twinkle picks one at random. **Less of the middle colors** favors
  those at both ends of the gradient. Switch it off to use all of them equally.

## Presets

| Preset | How it lights up | Follows the sound |
|---|---|---|
| **Twinklecat** | At once, then it fades | Yes |
| **Calm Twinklefox** | Quickly, then it fades slowly | No |
| **Calm Twinklecat** | At once, then it fades | No |
| **Christmas Lights** | Quickly, then it fades slowly, in red, orange, green, amber and blue | Yes |
