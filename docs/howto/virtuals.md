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

To see which light uses which LEDs, and which are left, open the device on the **Devices** page. It
also shows live what the whole device shows.

## Change the parts

**Where the LEDs are**, in the light settings, lists the parts of a light in their order.

- Switch on **Show the parts on the LEDs** to see them on the wall: each part gets a
  color, and the one you are changing turns white.
- The numbers are the first and the last LED of the part.
- **Runs backwards** turns a part around, for a strip that is mounted the other way.
- **Gap, no LEDs** skips some places, such as the space between two shelves. The effect
  then runs on behind it.
