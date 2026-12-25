# Finding devices

While LedFx runs, it looks for lights on your network and lists them under **Devices**, **Add a device**.
It searches some seconds after it starts, and then every ten minutes. **Search** looks at once. LedFx only lists what it
finds: you choose what to add.

## When it isn't found

1. Is it on, and does it need something first? See [the table](#what-ledfx-can-find).
2. Is it a type that LedFx can't find by itself? Those are named under the table.
3. Are LedFx and the light in the same network? Guest networks, and some routers with "client
   isolation" on, keep devices from hearing each other.
4. Does a firewall on LedFx's computer keep the answers away? Windows may ask once whether LedFx may use the
   network. Allow it in private networks.
5. Does LedFx run in Docker? It hears your network only if the container uses the network of its
   host (`network_mode: host`).

Whatever the reason is, you can always add the light by its IP address: see
[Add a light](../guide/add_a_light.md#by-hand).

Some types have a reason of their own:

- **WLED, Nanoleaf and Philips Hue** announce themselves by mDNS. Some routers don't pass that on between Wi-Fi
  and cable, and it can be off in a WLED's settings.
- **Govee:** no other program on LedFx's computer may use UDP port 4002. Home Assistant's Govee integration does.
- **Art-Net:** no other program on LedFx's computer may use UDP port 6454. LedFx's own lighting desk may, unless it
  listens on 127.0.0.1 only.
- **Something on LedFx's own computer** isn't listed, apart from OpenRGB and a Launchpad.

A device that LedFx has already isn't listed again.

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
Squares and Zengge / MagicHome lights is new in LedFx 3.0.0. We have tried it only with programs that
answer as those do, not with real ones. Please [tell us](../howto/report.md) if yours isn't found.

- An [Art-Net node](artnet.md) doesn't tell how many LEDs it has, and a [Govee light](govee.md) not how many
  segments. Type that before you add it. For another output of the same Art-Net node, add it by hand once more, with
  another universe.
- Some smart plugs answer like a MagicHome light. Don't add one: LedFx would switch it on and off.
- MagicHome lights that have only Bluetooth can't be found.

## When a light gets another address

Your router can give a light another IP address. LedFx then goes along by itself with a WLED, LIFX, Govee,
Twinkly Squares, Zengge / MagicHome and a Hue bridge. That can take ten minutes, until the next search. For the
others, and where LedFx isn't sure that it is the same light, the device stays offline: change its **Address** by hand.

LedFx isn't sure, for example, when you typed a name in place of the address, or when two devices in LedFx are the
same light.

To have no trouble with it, let your router always give each light the same address.

**Two lights that changed places.** When a light gets the address that another one had, it can show the colors of that
one until the next search. If a WLED is nowhere on the network, LedFx takes the WLED at its old address for its
replacement, such as one with a new board. Was the first one only switched off? Then change the address of the device by hand.

A name such as `wled-kitchen.local` works as an address only if LedFx's computer knows such names.

## When OpenRGB numbers its devices anew

OpenRGB gives its devices other numbers when you plug one in or out. LedFx knows a device by its name, its serial
number and its place in the computer, and stays with it. Two devices for which OpenRGB says the same in all of that
can't be told apart: they go by their order.

If the wrong one lights up, change **Device number in OpenRGB** on the device's page.

## Turning it off

Switch **Look for devices** off under **Settings**. **Search** still works then. So LedFx also doesn't go along when a light gets
another address.

**Look for WLEDs at the start** is something else: with it, LedFx adds each WLED that it finds when it starts, without asking.

With the [command line option](../launch.md) `--offline`, LedFx does neither. It looks only when you press **Search**.
