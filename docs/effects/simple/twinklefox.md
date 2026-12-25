# Twinklefox

LEDs light up and fade out one by one, each in its own time. Sound makes more of them light up, and
faster.

It is modeled on the effects Twinklefox and Twinklecat in
[WLED](https://kno.wled.ge/features/effects/), which don't follow sound.

![Four presets over 10 seconds, with a beat from the fifth second](../../_static/effects/simple/twinklefox/presets.png)

Each column is an LED and time runs down. The beat starts halfway. From left to right: **Default**,
**Twinklecat**, **Calm Twinklefox** and **Christmas Lights**.

## Settings

- **Speed** is how fast each LED lights up and fades: from half a minute at the slowest to half a second at
  the fastest. No two have the same speed: some take a third of that time.
- **Brightest moment** is when in its twinkle an LED is brightest. At the lowest it flashes on and then
  fades out. At the highest it fades in and goes out at once.
- **Density** is the share of the LEDs that is lit in silence.
- **Speed reactivity** and **Density reactivity** are how much the sound adds to the two. With both at 0
  the light doesn't follow the sound.
- **Gradient** has the colors, and each twinkle takes one by chance. **Less of the middle colors** favors
  those at both ends of the gradient. Switch it off to have all of them equally.

## Presets

| Preset | How it lights up | Follows the sound |
|---|---|---|
| **Twinklecat** | At once, then it fades | Yes |
| **Calm Twinklefox** | Quickly, then it fades slowly | No |
| **Calm Twinklecat** | At once, then it fades | No |
| **Christmas Lights** | Quickly, then it fades slowly, in red, orange, green, amber and blue | Yes |
