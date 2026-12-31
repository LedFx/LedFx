# Finding devices

While LedFx is running, it looks for lights on your network and lists them under **Devices**, **Add a device**.
It searches a few seconds after it starts, and then every ten minutes. Press **Search** to look right away. LedFx only
lists what it finds; you choose what to add.

## When it isn't found

1. Is it switched on, and does it need any setup first? See [the table](#what-ledfx-can-find).
2. Is it a type that LedFx can't find automatically? They're listed below the table.
3. Are LedFx and the light on the same network? Guest networks, and some routers with "client
   isolation" switched on, stop devices from seeing each other.
4. Is a firewall on the computer LedFx runs on blocking the replies? Windows may ask once whether LedFx can use the
   network. Allow it on private networks.
5. Is LedFx running in Docker? It can only see your network if the container uses its host's
   network (`network_mode: host`).

Whatever the reason, you can always add the light by its IP address: see
[Add a light](../guide/add_a_light.md#by-hand).

Some types have problems of their own:

- **WLED, Nanoleaf and Philips Hue** announce themselves over mDNS. Some routers don't pass it on between Wi-Fi
  and wired connections, and it can be switched off in a WLED's settings.
- **Govee:** no other program on the computer LedFx runs on can use UDP port 4002. Home Assistant's Govee integration
  uses it.
- **Art-Net:** no other program on the computer LedFx runs on can use UDP port 6454. LedFx's own lighting desk can,
  unless it only listens on 127.0.0.1.
- **Devices on the computer LedFx runs on** aren't listed, except OpenRGB and a Launchpad.

A device you've already added to LedFx isn't listed again.

## What LedFx can find

<!-- found: start -->

| Device | How LedFx finds it | What has to be on | What comes next |
|---|---|---|---|
| Art-Net | LedFx asks for it |  | Add it |
| Govee | LedFx asks for it | Turn on LAN Control for the light in the Govee app | Add it |
| Launchpad | LedFx asks for it |  | Add it |
| LIFX | It announces itself, and LedFx asks for it |  | Add it |
| Nanoleaf | It announces itself |  | Pair with it: its button has to be pressed |
| OpenRGB | LedFx asks for it | Start the SDK server in OpenRGB, on the computer that runs LedFx | Choose from its devices |
| Philips Hue | It announces itself |  | Pair with it: its button has to be pressed |
| Twinkly Squares | LedFx asks for it |  | Add it |
| WLED | It announces itself |  | Add it |
| Zengge / MagicHome | LedFx asks for it |  | Add it |

LedFx can't find these by itself, so add them by hand: Adalight, DDP, Dummy, E1.31 (sACN), Open Pixel Control, OSC, Raspberry Pi (WS281x), Raspberry Pi SPI (WS281x), Twinkly, UDP Realtime.

<!-- found: end -->

Finding Art-Net nodes, Govee lights, Hue bridges, Nanoleaf controllers, Twinkly
Squares and Zengge / MagicHome lights is new in LedFx 3.0.0. We've only tested it with programs that
imitate these devices, not with real ones. Please [tell us](../howto/report.md) if yours isn't found.

- An [Art-Net node](artnet.md) doesn't report how many LEDs it has, and a [Govee light](govee.md) doesn't report how
  many segments. Enter that before you add it. For another output of the same Art-Net node, add it again by hand, with
  another universe.
- Some smart plugs respond like a MagicHome light. Don't add one: LedFx would switch it on and off.
- MagicHome lights that have only Bluetooth can't be found.

## When a light's address changes

Your router can give a light a new IP address. LedFx follows the change automatically for a WLED, LIFX, Govee,
Twinkly Squares, Zengge / MagicHome and a Hue bridge. That can take up to ten minutes, until the next search. For
other types, and when LedFx isn't sure it's the same light, the device stays offline: change its **Address** by hand.

LedFx can't be sure, for example, when you typed a name instead of the address, or when two devices in LedFx are the
same light.

To avoid all this, set your router to always give each light the same address.

**Two lights that swapped addresses.** When a light gets another light's old address, it may show that light's colors
until the next search. If a WLED can't be found anywhere on the network, LedFx treats the WLED at its old address as its
replacement, such as one with a new board. If the first one was only switched off, change the device's address by hand.

A name such as `wled-kitchen.local` only works as an address if the computer LedFx runs on can look up such names.

## When OpenRGB renumbers its devices

OpenRGB renumbers its devices when you plug one in or unplug one. LedFx recognizes a device by its name, its serial
number and its place in the computer, and keeps track of it. Two devices that are the same in all three can't be told
apart, so LedFx goes by their order.

If the wrong one lights up, change **Device number in OpenRGB** on the device's page.

## Turning it off

Under **Settings**, switch off **Look for devices**. **Search** still works, but LedFx no longer follows a light to its new
address.

**Look for WLEDs at the start** is a different setting: when it's on, LedFx adds every WLED it finds when it starts, without asking.

With the [command line option](../launch.md) `--offline`, LedFx does neither. It looks only when you press **Search**.
