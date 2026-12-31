# Twinkly

LedFx controls Twinkly lights that accept a color for each LED over the network:
strings, clusters, icicles, curtains, matrices, nets, garlands, pre-lit trees,
light trees, Dots, Line, Flex, Festoon and more, in RGB and RGB+W, of the first
and second generation. Twinkly Squares have [a type of their own](twinkly_squares.md).

```{note}
None of the developers owns one of these lights. LedFx sends what others have
published and recorded, and has been tested with programs that imitate a Twinkly. Please
tell us how it works with yours in
[issue 2884](https://github.com/LedFx/LedFx/issues/2884).
```

## Adding a light

1. Set the light up in the Twinkly app, so that it's on your Wi-Fi network.
2. Look up its IP address, in the app or in your router.
3. In LedFx, add a device of the type **Twinkly** with this address.

LedFx reads the rest from the light: its LEDs, whether it has white ones, and
where they are.

## Settings

| Setting | What it does |
|---|---|
| Address | The IP address of the light |
| White LEDs, under **Advanced** | For an RGB+W light. **White instead of mixed white** takes what red, green and blue have in common and shows it with the white LEDs instead. **White on top of the colors** adds that white on top. **White stays off** uses only the colors. Other lights don't have white LEDs |
| Layout, under **Advanced** | **Automatic**: a matrix if the light's LEDs form a grid, as a curtain's do, otherwise a strip. **Strip**: always a strip, in the order of the cable |

LedFx goes by where the LEDs are, not by what the light is called. Most trees and
strings don't form a grid, so for now they're a strip, even if you mapped them with your phone.
A string whose LEDs do form a grid becomes a matrix: choose **Strip** if you want the
order of the cable.

## What to know

- **One app at a time.** A Twinkly only allows one login at a time. If you use the Twinkly
  app or Home Assistant's Twinkly integration while LedFx is playing, the light stops
  listening to LedFx, and LedFx leaves it to the other app. When you're done, stop
  the effect in LedFx and start it again. Switch off Home Assistant's integration
  while you use LedFx: it keeps logging in.
- **What it did before.** When LedFx stops, the light goes back to its own effect and
  brightness, unless someone else has taken it over or switched it off. If LedFx was force-closed
  or the computer it runs on lost power, the light may stay at full brightness: change it in the
  Twinkly app.
- **Speed.** LedFx never sends more frames a second than the light says it can show. The device's
  page tells you when that's fewer than you chose.
- **Groups.** Each light in a group is a separate device in LedFx. Add them all, and
  [combine them into one light](../howto/virtuals.md).
- **A light that you mapped again** in the app is read again the next time LedFx
  starts using it.

## Lights that don't work

- **Gold and Silver** lights don't have red, green and blue LEDs.
- The 2018 edition with **red, warm white and blue** LEDs: its color order
  isn't known.
- **Pro and Plus** controllers and **Lightwall**: their LEDs can't be set individually
  over the network.
