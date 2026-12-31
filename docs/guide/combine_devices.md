# One light from several devices

LedFx creates a light for each device. You can create more: one light made of several devices, so
that an effect runs across all of them, or a light for just part of a device.

(The API and older guides call a light a *virtual*, and its parts *segments*.)

## Several devices together

On the **Lights** page, press **New light**. Choose the devices, and how they should
play:

- **As one long strip**: the effect continues from one device to the next.
- **The same on each**: every device shows the whole effect.
- **As one picture**: for strips side by side, or panels that form one matrix. Next, you
  show LedFx [where the LEDs are](place_your_leds.md).

Two lights that use the same LEDs can't both be on at once. If you switch one on, the other
goes off. A device shows either its own light, or lights made of its parts.

## Parts of a device

Open the light, then **Light settings**, and press **Split into several lights**.
Choose how many, and drag the borders. Each part becomes a new light, and the old one remains. A part
takes over as soon as you give it an effect.

To see which light uses which LEDs, and which are unused, open the device on the **Devices** page. It
also shows a live view of the whole device. If a light covers several devices, the page says which part
of the light this device is.

## Change the parts

**Where the LEDs are**, in the light settings, lists a light's parts in order.

- Switch on **Show the parts on the LEDs** to see them on the wall: each part gets a
  color, and the one you're changing turns white.
- The numbers are the first and the last LED of the part.
- **Runs backwards** reverses a part, for a strip that is mounted the other way round.
- **Gap, no LEDs** skips some places, such as the space between two shelves. The effect
  then carries on after it.
