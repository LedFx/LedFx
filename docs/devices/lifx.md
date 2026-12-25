# LIFX

LedFx lights LIFX bulbs, strips, tiles, ceiling lights and mirrors, straight over your Wi-Fi.

## Setup

LedFx looks for LIFX lights by itself. Open **Devices** and press **Add a device**: they
are under **Found on your network**, where you press **Add**. LedFx asks the light what it is, and how many
LEDs it has.

It isn't listed? Then choose **LIFX** under **Choose a type**, type a name and its **Address**, and press
**Add**. Your router shows the address. Let it always give the light the same one.

Are your lights in another network, such as a VLAN? Then change **LIFX broadcast address**
under **Settings**, **Advanced**, to the broadcast address of that network. **LIFX search
(seconds)** says how long LedFx waits for an answer.

## What each kind shows

| Light | In LedFx |
|---|---|
| Bulb, downlight | One color for the whole light, at most 20 times a second |
| Strip: Z, Lightstrip, Beam, Neon, String | A strip, with a color for each zone |
| Tile, Candle, Path, Spot, Tube, Luna, Ceiling | A picture. Few zones, as on a Path or a Spot, are enough for colors that flow, but not for text |
| Mirror | Two rings: see below |

### LIFX Mirror

The Mirror has a front ring that faces the room, and a back ring that faces the wall, with 25 zones each. LedFx
makes a light for the whole Mirror, front first, and one for each ring, with **Front** and **Back** in its name. So
each ring can have its own effect. The same effect runs in the same direction on both. To turn
one round, switch **Reverse** on for its part.

### Several LIFX Tiles

LedFx draws one picture over all the tiles of a chain, laid out as you arranged them in the LIFX app, and
turns it for tiles that hang sideways or upside down. Where there is space between them, the picture goes on, but
nothing shows it.

Tiles that you haven't arranged in the LIFX app yet stand side by side in the picture, in the order of
the chain. After you arrange them, restart LedFx: it reads the arrangement when it starts.

## When something is wrong

- **LedFx doesn't find it.** The light has to be on, in your Wi-Fi, and in the same network as LedFx. See
  [Finding devices](finding_devices.md).
- **It stutters.** Lower **Frames per second** under **Advanced**, to 15 or 20. Let only one
  program use the light at a time. See also [Lights that stutter or lag](../troubleshoot/network.md).
