# LIFX

LedFx controls LIFX bulbs, strips, tiles, ceiling lights and mirrors, directly over your Wi-Fi.

## Setup

LedFx looks for LIFX lights automatically. Open **Devices** and press **Add a device**: they're
listed under **Found on your network**. Press **Add**, and LedFx asks the light what kind it is and how many
LEDs it has.

Not listed? Choose **LIFX** under **Choose a type**, type a name and its **Address**, and press
**Add**. Your router shows the address; set it to always give the light the same one.

If your lights are on another network, such as a VLAN, change **LIFX broadcast address**
under **Settings**, **Advanced**, to the broadcast address of that network.

## What each kind shows

| Light | In LedFx |
|---|---|
| Bulb, downlight | One color for the whole light, at most 20 times a second |
| Strip: Z, Lightstrip, Beam, Neon, String | A strip, with a color for each zone |
| Tile, Candle, Path, Spot, Tube, Luna, Ceiling | A picture. Lights with few zones, such as a Path or a Spot, can show flowing colors, but not text |
| Mirror | Two rings: see below |

### LIFX Mirror

The Mirror has a front ring that faces the room and a back ring that faces the wall, each with 25 zones. LedFx
creates a light for the whole Mirror, front first, and one for each ring, with **Front** or **Back** in its name, so
each ring can have its own effect. The same effect runs in the same direction on both rings. To
have one run the other way, switch on **Reverse** in its effect's settings.

### Several LIFX Tiles

LedFx draws one picture across all the tiles in a chain, laid out as you arranged them in the LIFX app, and
rotates it for tiles that hang sideways or upside down. Where there are gaps between tiles, the picture carries on,
but nothing shows that part.

Tiles you haven't arranged in the LIFX app yet are placed side by side in the picture, in the order of
the chain. After you arrange them, restart LedFx: it reads the arrangement when it starts.

## When something is wrong

- **LedFx can't find it.** The light has to be switched on, connected to your Wi-Fi, and on the same network as LedFx. See
  [Finding devices](finding_devices.md).
- **It stutters.** Under **Advanced**, lower **Frames per second** to 15 or 20. Only let one
  program use the light at a time. See also [Lights that stutter or lag](../troubleshoot/network.md).
