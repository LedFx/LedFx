# Art-Net

Art-Net sends DMX, the language of stage lights, over the network. Many LED controllers support it too. DMX
is divided into *universes* of 512 channels. Each LED uses three of them, for red, green and blue.

LedFx [finds Art-Net nodes](finding_devices.md) automatically, along with their address and first
universe. It can't tell how many LEDs are connected or what color order they use, so enter those yourself.

## Settings

- **Number of LEDs**: how many LEDs the device has.
- **Universe**: the first universe the device listens to. When a universe is full, LedFx continues in the
  next one. Art-Net counts from 0, but some devices and programs count from 1, so their universe 1 is universe 0 here.

The other settings are under **Advanced**:

- **Port**: 6454, unless you changed it on the device.
- **Color order**: try another one if the colors are swapped.
- **White LEDs**: for a strip with white LEDs, see [below](#white-leds).
- **Channels in a universe**: 510 is enough for 170 LEDs with three colors. With white LEDs, use 512.
- **First channel**: the channel where the device starts in its first universe.
- **Show all universes at once**: try this if a picture that spans several universes doesn't change everywhere at the
  same time. LedFx then sends ArtSync after each picture, and the device waits for it. The device has to support
  ArtSync. The setting applies to every device that shares a universe with this one.

### White LEDs

An LED with white uses four channels, with white last.

- **No white LEDs**: three channels for each LED.
- **Keep them off**: the fourth channel is sent, but it's always 0.
- **Add them for more brightness**: white is set to the amount that red, green and blue have in common, and those
  stay as they are. This is the brightest option.
- **Use them for white**: the same, but that amount is taken away from red, green and blue.

A universe holds 128 of these LEDs. Set **Channels in a universe** to 512, or LedFx splits the 128th LED across
two universes.

### Channels before and after the LEDs

Some DMX lights need other channels besides the colors, such as one for brightness. Enter values from
0 to 255, separated by commas. These values never change. Check the light's manual for the right
values: a wrong one, such as 255 for a strobe, can make the light flash constantly.

| The light expects | Channels before the LEDs | Channels after the LEDs | LedFx sends |
|---|---|---|---|
| Brightness, then the color | `255` | | `255, R, G, B` |
| The color, then brightness | | `255` | `R, G, B, 255` |
| Brightness, three channels that stay off, then the color | `255, 0, 0, 0` | | `255, 0, 0, 0, R, G, B` |

### LEDs for each device

Several DMX lights of the same kind can share a universe, one after another, each with its own channels before
and after the color. Add them as one device, and enter how many LEDs each one has under **LEDs for each device**.
With 0, all the LEDs belong to one light.

For example, with 6 LEDs, `255` before and `0, 0` after them:

| LEDs for each device | LedFx sends |
|---|---|
| 0 | `255, RGB1, RGB2, RGB3, RGB4, RGB5, RGB6, 0, 0` |
| 1 | `255, RGB1, 0, 0, 255, RGB2, 0, 0, 255, RGB3, 0, 0,` and so on, for six lights |
| 3 | `255, RGB1, RGB2, RGB3, 0, 0, 255, RGB4, RGB5, RGB6, 0, 0` |
| 4 | `255, RGB1, RGB2, RGB3, RGB4, 0, 0`. LEDs 5 and 6 don't fill a light, so they are left out |

## Several devices in one universe

Lights can share a universe. Add each one as its own device with the same **Address** and **Universe**, and give
each one its own **First channel**. LedFx sends the universe once, with the colors for all of them, so they don't
turn each other dark.

For example, take two bars with 16 LEDs each. The first one starts at channel 1 and uses 48 channels, so the
second one starts at channel 49.

- If the channels overlap, LedFx refuses the second device and tells you which device is already using them.
- **Channels in a universe** can differ. A long device continues in the next universe after its own number of channels.
- **Even number of channels**: it's enough that one of the devices has it on.
- The devices can have different frame rates. LedFx sends the universe as often as the fastest one needs.
- An Art-Net device and an [sACN](sacn.md) device can't share a universe.
