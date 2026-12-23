# One light of several devices

LedFx makes a light for each device. You can make more: one light of several devices, so
that an effect runs along all of them, or a light of only a part of a device.

(The API and older guides call a light a *virtual*, and its parts *segments*.)

## Several devices together

On the **Lights** page, press **New light**. Choose the devices, and how they should
play:

- **As one long strip**: the effect runs on from one device to the next.
- **The same on each**: every device shows the whole effect.
- **As one picture**: for strips side by side, or panels that make one matrix. Next, you
  show LedFx [where the LEDs are](mapping.md).

Two lights that use the same LEDs can't be on at once. If you switch one on, the other
goes off. A device shows either its own light, or lights made of its parts.

## Parts of a device

Open the light, then **Light settings**, and press **Split into several lights**.
Choose how many, and drag the borders. Each part becomes a new light, and the old one stays. A part
takes over once you give it an effect.

## Change the parts

**Where the LEDs are**, in the light settings, lists the parts of a light in their order.

- Switch on **Show the parts on the LEDs** to see them on the wall: each part gets a
  colour, and the one you are changing turns white.
- The numbers are the first and the last LED of the part.
- **Runs backwards** turns a part around, for a strip that is mounted the other way.
- **Gap, no LEDs** skips some places, such as the space between two shelves. The effect
  then runs on behind it.

## Gaps in the API

A gap is a segment with the device id `gap`, and it needs no device.

Older versions of the matrix editor sent `gap-` and the virtual's id instead, and made a
dummy device with that name. The update to LedFx 3.0.0 turns those segments into gaps
and removes the dummy devices. After it, a device may have any name, also one that starts
with `gap-`.
