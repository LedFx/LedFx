# Art-Net

Art-Net sends DMX, the language of stage lights, over the network. Many LED controllers take it too. DMX
counts in *universes* of 512 channels. An LED takes three of them, for red, green and blue.

LedFx [finds Art-Net nodes](finding_devices.md) by itself, with their address and first
universe. It can't tell how many LEDs are connected, nor in which order they take
their colors: enter that yourself.

## Settings

- **Number of LEDs**: how many LEDs the device has.
- **Universe**: the first one that the device listens to. LedFx goes on in the next universe when one is
  full. Art-Net counts from 0. Some devices and programs count from 1: their universe 1 is then 0 here.
- **Color order**: try another one if colors are swapped.
- **White LEDs**: for a strip with white LEDs, see [below](#white-leds).

The others are under **Advanced**:

- **Channels in a universe**: 510 is enough for 170 LEDs with three colors. With white LEDs, take 512.
- **First channel**: where the device starts in its first universe.
- **Port**: 6454, unless you changed it on the device.

### White LEDs

An LED with white takes four channels, and white comes last.

- **The strip has no white**: three channels for each LED.
- **White stays off**: the fourth channel is there, but always 0.
- **White on top of the colors**: white gets as much as red, green and blue have in common, and these stay
  as they are. This is the brightest.
- **White in place of mixed white**: the same, but red, green and blue get that much less.

A universe holds 128 such LEDs. Set **Channels in a universe** to 512, or LedFx puts the 128th LED half in one
universe and half in the next.

### Channels before and after the LEDs

Some DMX lights want something else beside the colors, such as a channel for the brightness. Type the values from
0 to 255, with a comma between them. They always stay the same. Check the light's manual for the right
values: a wrong one, such as 255 for a strobe, can make the light flash constantly.

| The light wants | Channels before the LEDs | Channels after the LEDs | LedFx sends |
|---|---|---|---|
| Brightness, then the color | `255` | | `255, R, G, B` |
| The color, then brightness | | `255` | `R, G, B, 255` |
| Brightness, three channels that stay off, then the color | `255, 0, 0, 0` | | `255, 0, 0, 0, R, G, B` |

### LEDs for each device

Several DMX lights of the same kind can share a universe, one after the other. Each wants its own channels before and
after the color. Add them as one device, and type how many LEDs each of them has under **LEDs for each device**. With
0, one light has all of them.

For example, with 6 LEDs, `255` before and `0, 0` after them:

| LEDs for each device | LedFx sends |
|---|---|
| 0 | `255, RGB1, RGB2, RGB3, RGB4, RGB5, RGB6, 0, 0` |
| 1 | `255, RGB1, 0, 0, 255, RGB2, 0, 0, 255, RGB3, 0, 0,` and so on, for six lights |
| 3 | `255, RGB1, RGB2, RGB3, 0, 0, 255, RGB4, RGB5, RGB6, 0, 0` |
| 4 | `255, RGB1, RGB2, RGB3, RGB4, 0, 0`. LEDs 5 and 6 don't fill a light, so they are left out |
