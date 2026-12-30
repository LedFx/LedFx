# OSC

OSC is a way for programs and stage gear to talk to each other over the network. With this device, LedFx sends
its colors as OSC messages, to a program of yours that can do something with them. For LED strips and lights
that take [DDP](ddp.md) or [Art-Net](artnet.md), use those instead.

## Set it up

Open **Devices**, press **Add a device** and choose **OSC**.

- **Address** and **Port**: the computer that your program runs on, and the port where it listens for OSC. Keep it in your
  own network: OSC has no password.
- **Number of lights**: for how many LEDs or bulbs LedFx sends colors.
- **Path**: where the messages go, such as `/0/dmx/{address}`. LedFx puts a number in place of `{address}`.
- **First number**: the one it starts with. It goes up by one with each message.
- **Send type**: what your program expects. See below.

## What LedFx sends

Each color is a number from 0 to 1. With the path above, and 0 as the first number:

| Send type | The messages for two lights |
|---|---|
| **A message per LED, as a list** | `/0/dmx/0 [R, G, B]` and `/0/dmx/1 [R, G, B]` |
| **A message per LED, three numbers** | `/0/dmx/0 R G B` and `/0/dmx/1 R G B` |
| **A message per color of an LED** | `/0/dmx/0 R`, `/0/dmx/1 G`, `/0/dmx/2 B`, and `/0/dmx/3 R`, `/0/dmx/4 G`, `/0/dmx/5 B` |
| **One message for all LEDs** | `/0/dmx/0 [[R, G, B], [R, G, B]]` |

LedFx sends a message for every light each time one of them changes.
While nothing changes, it sends the same messages again every 2 seconds:
that is how it finds out that your program is gone, and shows the device offline.
It can only do so if your network or the program's computer says that nothing arrives.
With a firewall that drops messages in silence, the device goes on showing online.
A program that starts again, or missed a message, has the right colors after that too.
