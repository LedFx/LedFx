# DDP

[DDP](http://www.3waylabs.com/ddp/) (Distributed Display Protocol) sends colors to LED controllers
over the network. If your controller takes DDP as well as [Art-Net](artnet.md) or E1.31, choose DDP. It
has no universes, so there is less to set up. A packet holds the colors of 480 LEDs, where one universe
of the others holds 170.

[ESPixelStick](https://github.com/forkineye/ESPixelStick) takes it, for example. For a WLED, choose the
type **WLED** instead: LedFx then uses DDP too, and reads the number of LEDs by itself.

## Set it up

Open **Devices**, press **Add a device** and choose **DDP**. LedFx can't find DDP controllers by itself, so
type the **Address** and the **Number of LEDs**. The rest is right for most controllers:

- **Port**, under **Advanced**: 4048, unless you changed it on the controller.
- **Output of the device**, under **Advanced**: 1. A controller with several outputs can have a number for
  each, which its manual says. To give each output an effect of its own, add the controller once for each
  number.

LedFx sends red, green and blue. It doesn't send a color for white LEDs over DDP.
