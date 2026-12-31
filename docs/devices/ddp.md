# DDP

[DDP](http://www.3waylabs.com/ddp/) (Distributed Display Protocol) sends colors to LED controllers
over the network. If your controller supports DDP as well as [Art-Net](artnet.md) or E1.31, choose DDP. It
has no universes, so there's less to set up. One packet holds the colors of 480 LEDs, while a universe in the
other two holds 170.

[ESPixelStick](https://github.com/forkineye/ESPixelStick) supports it, for example. For a WLED, choose the
type **WLED** instead: LedFx still uses DDP, and reads the number of LEDs automatically.

## Set it up

Open **Devices**, press **Add a device** and choose **DDP**. LedFx can't find DDP controllers automatically, so
type the **Address** and the **Number of LEDs**. The other settings suit most controllers:

- **Port**, under **Advanced**: 4048, unless you changed it on the controller.
- **Output of the device**, under **Advanced**: 1. A controller with several outputs can have a number for
  each one; its manual tells you which. To give each output its own effect, add the controller once for each
  number.

LedFx sends red, green and blue. It doesn't send anything for white LEDs over DDP.
