# Twinkly

LedFx drives Twinkly lights that take a color for each LED over the network:
strings, clusters, icicles, curtains, matrices, nets, garlands, pre-lit trees,
light trees, Dots, Line, Flex, Festoon and more, in RGB and RGB+W, of the first
and the second generation. Twinkly Squares have [a type of their own](twinkly_squares.md).

```{note}
None of the developers has one of these lights. LedFx sends what others have
published and recorded, and was tried with programs that play a Twinkly. Please
tell us how it works with yours, in
[issue 2884](https://github.com/LedFx/LedFx/issues/2884).
```

## Adding a light

1. Set the light up in the Twinkly app, so that it is in your Wi-Fi network.
2. Look up its IP address, in the app or in your router.
3. Add a device of the type **Twinkly** in LedFx with this address.

LedFx reads the rest from the light: its LEDs, whether they have white ones, and
where they are.

## Settings

| Setting | What it does |
|---|---|
| Address | The IP address of the light |
| Layout | **Automatic**: a matrix if the light's LEDs form a grid, as those of a curtain do, otherwise a strip. **Strip**: always a strip, in the order of the cable |
| White LEDs | For an RGB+W light. **White in place of mixed white** takes what red, green and blue have in common and shows it with white. **White on top of the colors** adds white to it. **White stays off** uses only the colors. Other lights have no white LEDs |

LedFx goes by where the LEDs are, not by what the light is called. Most trees and
strings form no grid, and are a strip for now, also if you mapped them with your phone.
A string whose LEDs do form a grid becomes a matrix: choose **Strip** if you want the
order of the cable.

## What to know

- **One app at a time.** A Twinkly has room for one login. If you use the Twinkly
  app or Home Assistant's Twinkly integration while LedFx plays, the light stops
  listening to LedFx, and LedFx leaves it to the other app. When you are done, stop
  the effect in LedFx and start it again. Switch Home Assistant's integration off
  meanwhile: it logs in again and again.
- **What it did before.** When LedFx stops, the light goes back to its own effect and
  brightness, unless somebody else took it over or turned it off. If LedFx was killed
  or its computer lost power, the light may stay at full brightness: set it in the
  Twinkly app.
- **Speed.** LedFx sends no more frames a second than the light says it can show. The page of the
  device says so when that is fewer than you chose.
- **Groups.** Each light of a group is a device of its own in LedFx. Add them all, and
  [make one light of them](../howto/virtuals.md).
- **A light that was mapped anew** in the app is read again the next time that LedFx
  starts to use it.

## Lights that don't work

- **Gold and Silver** lights have no red, green and blue LEDs.
- The edition of 2018 with **red, warm white and blue** LEDs: the order of its colors
  is not known.
- **Pro and Plus** controllers and **Lightwall**: their LEDs can't be set one by one
  over the network.
