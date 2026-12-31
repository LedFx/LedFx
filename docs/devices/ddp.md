# DDP

[DDP](http://www.3waylabs.com/ddp/) (Distributed Display Protocol) sends colors to LED controllers
over the network. If your controller takes DDP as well as [Art-Net](artnet.md) or E1.31, choose DDP. It
has no universes, so there is less to set up. A packet holds the colors of 480 LEDs, or of 360 if LedFx
sends white too. One universe of the others holds 170 at most.

[ESPixelStick](https://github.com/forkineye/ESPixelStick) takes it, for example. For a WLED, choose the
type **WLED** instead: LedFx then uses DDP too, and reads the number of LEDs by itself.

## Set it up

Open **Devices**, press **Add a device** and choose **DDP**. LedFx can't find DDP controllers by itself, so
type the **Address** and the **Number of LEDs**. The rest is right for most controllers:

- **Port**, under **Advanced**: 4048, unless you changed it on the controller.
- **Output of the device**, under **Advanced**: 1. A controller with several outputs can have a number for
  each, which its manual says. To give each output an effect of its own, add the controller once for each
  number.
- **Color order**, under **Advanced**: try another one if colors are swapped.
- **White LEDs**, under **Advanced**: for a strip with white LEDs, if the controller takes white over DDP.
  The choices are the same as [for Art-Net](artnet.md#white-leds).

A WLED can make white by itself, so it doesn't need **White LEDs**. If you use it there all the same, the WLED
has to be version 0.14 or newer: an older one reads the colors wrong.
