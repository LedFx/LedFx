# Finding devices

While LedFx runs, it listens for devices and hubs on your network. It searches some
seconds after it starts, and then every ten minutes. It adds nothing by itself: it
only lists what it found.

## What LedFx can find

<!-- found: start -->

| Device | How LedFx finds it | What has to be on | What comes next |
|---|---|---|---|
| Launchpad | LedFx asks for it |  | Add it |
| LIFX | It announces itself, and LedFx asks for it |  | Add it |
| OpenRGB | LedFx asks for it | Start the SDK server in OpenRGB, on the computer that runs LedFx | Choose from its devices |
| Philips Hue | It announces itself |  | Pair with it: its button has to be pressed |
| WLED | It announces itself |  | Add it |

LedFx can't find these by itself, so add them by hand: Adalight, Art-Net, DDP, Dummy, E1.31 (sACN), Govee, Nanoleaf, Open Pixel Control, OSC, Raspberry Pi (WS281x), Raspberry Pi SPI (WS281x), Twinkly Squares, UDP Realtime, Zengge / MagicHome.

<!-- found: end -->

Finding a Hue bridge is new in LedFx 3.0.0, and nobody has tried it with a real
bridge yet, only with a program that announces itself as one does. Please tell us
if yours isn't found.

## When it isn't found

- LedFx and the device have to be in the same network. Guest networks, and some
  routers with "client isolation" on, keep devices from hearing each other.
- WLED and Hue bridges announce themselves by mDNS. If mDNS is turned off in the
  WLED's settings, or your router doesn't pass it on between Wi-Fi and cable, add
  the device by its IP address.
- In a container, LedFx hears your network only if the container uses the network of
  its host (`network_mode: host`).
- Windows may ask once whether LedFx may use the network. Allow it in private
  networks, or its firewall keeps the answers from LedFx.
- A device that LedFx has already isn't listed, also when its address has changed.

## Turning it off

The setting `find_devices` turns off the listening and the searches. So does the
[command line option](../launch.md) `--offline`. A search that you start yourself
still works.
