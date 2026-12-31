# E1.31 (sACN)

sACN, also called E1.31, sends DMX over the network, just like [Art-Net](artnet.md). DMX is the language of
stage lights. It's divided into *universes* of 512 channels, and each LED uses three of them: one each for red,
green and blue.

For a WLED, choose the type **WLED** instead. If your controller also supports [DDP](ddp.md) and only needs
colors, choose that: there are no universes, so there's less to set up. Use sACN for lights that need other
channels too, such as a dimmer.

## Settings

LedFx can't find sACN devices automatically, so enter these yourself:

- **Send to**: most controllers support both options. Sending to one address puts less load on your network, but
  you have to enter the **Address**. Sending to the whole network doesn't need one.
- **Number of LEDs**: how many LEDs the device has.
- **Universe**: the first universe the device listens to. When it's full, LedFx continues in the next one. sACN
  counts from 1.

The rest are under **Advanced**:

- **Channels in a universe**: 510 is enough for 170 LEDs with three colors. Use 512 if you have white LEDs.
- **Channels to skip**: how many channels of the first universe come before the device. If its manual or display
  says it starts at channel 129, skip 128.
- **Priority**: if several programs send to the device, it follows the one with the highest number.
- **Channels before the LEDs**, **Channels after the LEDs** and **LEDs for each device**: for lights that need
  more than colors, such as a value for a dimmer. They work
  [the same way as for Art-Net](artnet.md#channels-before-and-after-the-leds).
- **Color order**: try another one if the colors are swapped.
- **White LEDs**: for strips with white LEDs. The choices are [the same as for Art-Net](artnet.md#white-leds).

## Several devices in one universe

This works [the same way as for Art-Net](artnet.md#several-devices-in-one-universe). Add each light as its own
device with the same **Send to**, **Address** and **Universe**, and give each one its own **Channels to skip**.
**Channels in a universe** and **Priority** have to be the same for all of them. On the network, they show up as
one source, named after the device that LedFx opened first.
