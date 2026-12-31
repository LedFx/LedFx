# Tell LedFx where your LEDs are

An effect for a matrix draws a picture. For it to look right, LedFx has to know where each
LED is: how a panel is wired, or where your strips hang.

A matrix that is set up in WLED before you add it needs nothing more: LedFx gets
its rows from the WLED. If you change it in WLED later, change it here too.

## Open it

- For a device you've just added, press **Place them on a picture** on its light's page,
  below the picture. The button stays there until you choose an effect.
- For a new light made of several devices, press **New light** on the **Lights** page and
  choose **As one picture**.
- For an existing light, open its **Light settings**. Under **Where the LEDs are**, press
  **Change** or **Place them on a picture**. A light set to **The same on each** of its
  devices has neither button. First set its **Several devices or parts** to **One effect across all of
  them**.

![A panel of 16 by 16 LEDs, and the questions about the order of its LEDs](../_static/guide/layout.jpg)

You see your LEDs from the front. The large dot is the first LED of each device.

## Place your devices

1. Drag each device to where it really is. Places without an LED become gaps automatically.
2. To add another device, press **Add LEDs**.
3. If a panel shows a jumble, LedFx has the order of its LEDs wrong. Press the panel, then
   **Find the order of the LEDs**: some LEDs light up, and you show where you see them. Or answer the
   questions yourself: where the first LED is, which way the wire goes, and where the next
   line starts.
4. Press **Check**, then anywhere on the picture. The LED there turns white. Is it where you pressed?
5. Press **Save**.

**Undo** reverses the last step, and **Cut off empty edges** shrinks the picture to fit
your LEDs.

## Shapes that aren't a rectangle

- **A strip around a screen or window**: press it, then **Around a screen or window…**,
  and count the LEDs on each side.
- **The wire skips a place**, such as a cut corner: choose **No LED here** and mark it.
- **An LED should stay dark**: choose **Leave an LED dark** and mark it.

## Use it

Give the light an effect from **Matrix**. These use both the rows and the columns.
