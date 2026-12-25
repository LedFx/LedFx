# Twinkly Squares

LedFx draws one picture over all the panels of a set of Twinkly Squares. Each panel has 8 by 8 LEDs. For
other Twinkly lights, see [Twinkly](twinkly.md).

The panels have to form a full rectangle, such as 2 by 3 or 1 by 6. LedFx can't use other shapes.

## Set it up

1. Put the panels up, and let the Twinkly app find out how they hang. LedFx takes that from them.
2. In LedFx, open **Devices** and press **Add a device**. LedFx [finds the Squares](finding_devices.md), with
   the number of panels: press **Add**.

They aren't listed? Then choose **Twinkly Squares** under **Choose a type**. Type a name, the
**Address** and the **Number of panels**, and press **Add**. The Twinkly app or your router shows the
address.

LedFx reads the number of LEDs and the rows from the Squares when it connects.

## What to know

- **Did you add or move panels?** Let the app find out how they hang. LedFx reads it again the next
  time that it starts to use them.
- **One app at a time.** When the Twinkly app logs in, the Squares may stop listening to LedFx.
- **Brightness.** LedFx switches the Squares on, and sets them to 100%. When LedFx stops, they show their own
  effects again, also if they were off before.
- **It stutters?** Lower **Frames per second** under **Advanced**, to 30 for example.
