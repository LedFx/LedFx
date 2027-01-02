# OSC

OSC is a way for programs and stage gear to talk to each other over the network. With this device, LedFx sends
its colors as OSC messages to a program of yours that can use them. For LED strips and lights
that support [DDP](ddp.md) or [Art-Net](artnet.md), use those instead. To operate LedFx from that program, see
[Buttons and faders over OSC](../howto/osc_control.md).

## Set it up

Open **Devices**, press **Add a device** and choose **OSC**.

- **Address** and **Port**: the computer that your program runs on, and the port it listens on for OSC. Keep it on your
  own network: OSC has no password.
- **Number of lights**: how many LEDs or bulbs LedFx sends colors for.
- **Path**: where the messages go, such as `/0/dmx/{address}`. LedFx replaces `{address}` with a number.
- **First number**: the number it starts with. It goes up by one with each message.
- **Send type**: what your program expects. See below.

## What LedFx sends

Each color is a number from 0 to 1. With the path above, and 0 as the first number:

| Send type | The messages for two lights |
|---|---|
| **A message per LED, as a list** | `/0/dmx/0 [R, G, B]` and `/0/dmx/1 [R, G, B]` |
| **A message per LED, three numbers** | `/0/dmx/0 R G B` and `/0/dmx/1 R G B` |
| **A message per color of an LED** | `/0/dmx/0 R`, `/0/dmx/1 G`, `/0/dmx/2 B`, and `/0/dmx/3 R`, `/0/dmx/4 G`, `/0/dmx/5 B` |
| **One message for all LEDs** | `/0/dmx/0 [[R, G, B], [R, G, B]]` |

LedFx sends a message for every light each time any of them changes.
While nothing changes, it sends the same messages again every 2 seconds:
that's how it notices that your program has gone, and shows the device as offline.
It can only notice if your network or the program's computer reports that the messages aren't arriving.
If a firewall silently drops the messages, the device keeps showing as online.
The repeats also give a program that restarted, or missed a message, the right colors again.
