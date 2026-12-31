# Twinkly Squares

LedFx draws one picture across all the panels in a set of Twinkly Squares. Each panel has 8 by 8 LEDs. For
other Twinkly lights, see [Twinkly](twinkly.md).

The panels have to form a full rectangle, such as 2 by 3 or 1 by 6. LedFx can't use other shapes.

## Set it up

1. Put up the panels, and let the Twinkly app work out how they're arranged. LedFx reads that from them.
2. In LedFx, open **Devices** and press **Add a device**. LedFx [finds the Squares](finding_devices.md) and
   the number of panels: press **Add**.

Not listed? Choose **Twinkly Squares** under **Choose a type**. Type a name, the
**Address** and the **Number of panels**, and press **Add**. The Twinkly app or your router shows the
address.

LedFx reads the number of LEDs and the rows from the Squares when it connects.

## What to know

- **Did you add or move panels?** Let the app work out how they're arranged again. LedFx reads that the next
  time it starts using them.
- **One app at a time.** When the Twinkly app logs in, the Squares may stop listening to LedFx.
- **Brightness.** LedFx switches the Squares on, and sets them to 100%. When LedFx stops, they go back to their own
  effects, even if they were off before.
- **Does it stutter?** Under **Advanced**, lower **Frames per second**, to 30 for example.
