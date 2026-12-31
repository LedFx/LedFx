# E1.31 (sACN)

sACN, also called E1.31, sends DMX, the language of stage lights, over the network, as
[Art-Net](artnet.md) does. DMX counts in *universes* of 512 channels. An LED takes three of them, for red,
green and blue.

For a WLED, choose the type **WLED** instead. If your controller takes DDP too, choose [DDP](ddp.md): it has
no universes, so there is less to set up.

## Settings

LedFx can't find sACN devices by itself, so enter these yourself:

- **Send to**: most controllers take both. To one address is lighter on the network, and needs the **Address**.
  To the whole network needs none.
- **Number of LEDs**: how many LEDs the device has.
- **Universe**: the first one that the device listens to. LedFx goes on in the next universe when one is
  full. sACN counts from 1.

The others are under **Advanced**:

- **Channels in a universe**: 510 is enough for 170 LEDs with three colors. With white LEDs, take 512.
- **Channels to skip**: how many channels of the first universe come before the device. If its manual or its
  display says that it starts at channel 129, skip 128.
- **Priority**: if several programs send to the device, it follows the one with the highest number.
- **Channels before the LEDs**, **Channels after the LEDs** and **LEDs for each device**: for lights that want
  something else beside the color, such as a dimmer. They work [as with Art-Net](artnet.md#channels-before-and-after-the-leds).
- **Color order**: try another one if colors are swapped.
- **White LEDs**: for a strip with white LEDs. The choices are the same as [for Art-Net](artnet.md#white-leds).
