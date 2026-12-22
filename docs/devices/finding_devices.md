# Finding devices

While LedFx runs, it listens for devices and hubs on your network. It searches some
seconds after it starts, and then every ten minutes. When its computer comes onto a
network later, as with a Wi-Fi that is slow to start, LedFx searches within a
minute. It adds nothing by itself: it only lists what it found.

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
Squares and Zengge / MagicHome lights is new in LedFx 3.0.0, and nobody has tried it
with real ones yet, only with programs that answer as those do. Please tell us if
yours isn't found.

An [Art-Net node](artnet.md) knows its universes, but not how many pixels are connected
to it: enter that when you add it. LedFx fills in the first universe that the node puts
out. For another one of its outputs, change the universe, or add the node by hand once
more. LedFx lists no node that is a WLED, as it finds those as WLEDs. Nodes answer to
UDP port 6454 only, so LedFx can't look for them while another program on the same
computer uses that port, or while LedFx's own DMX Input listens on 127.0.0.1 only.
Every search asks from that port for three seconds.

A [Govee light](govee.md) doesn't tell how many segments it has. Look that up in the
Govee app, and enter it when you add the light. While another program on the same
computer uses UDP port 4002, such as Home Assistant with its Govee integration, LedFx
can't look for Govee lights.

Of the Twinkly lights, LedFx lists only [Squares](twinkly_squares.md). Add the others,
such as Strings, Curtain, Icicle, Cluster and Dots, by hand as a [Twinkly](twinkly.md).

Some smart plugs have the same Wi-Fi module as MagicHome lights and give the same
answer, so LedFx may list one as a light. Don't add it: LedFx would switch it on and
off. MagicHome lights that use only Bluetooth can't be found.

## When it isn't found

- LedFx and the device have to be in the same network. Guest networks, and some
  routers with "client isolation" on, keep devices from hearing each other.
- WLED, Nanoleaf controllers and Hue bridges announce themselves by mDNS. If mDNS
  is turned off in the WLED's settings, or your router doesn't pass it on between
  Wi-Fi and cable, add the device by its IP address.
- In a container, LedFx hears your network only if the container uses the network of
  its host (`network_mode: host`).
- Windows may ask once whether LedFx may use the network. Allow it in private
  networks, or its firewall keeps the answers from LedFx.
- A device that LedFx has already isn't listed. When LedFx finds one at another address,
  and doesn't take that by itself, the list says so. A Hue bridge is then listed as a
  new one. So is a light that LedFx has by an IP address, and hasn't found or connected
  to there since 3.0.0: change the address of its device by hand.
- Apart from OpenRGB and a Launchpad, LedFx doesn't list what runs on its own
  computer. Add that by hand.

## When a light gets another address

Your router can give a light another IP address. LedFx finds that out for WLED, LIFX,
Govee, Twinkly Squares and Zengge / MagicHome when it searches, which is every ten
minutes, or when the light announces itself. It looks a second time. It also asks the
old address of a WLED or a LIFX up to three times within some ten seconds, as the light
may only be starting. If the light answers only at the new one, LedFx takes that into
the device's settings and connects again. The log says so.

When another WLED got the old address, LedFx doesn't send it what was meant for the
first. The device is offline until its own WLED is found. If that is nowhere on the
network, LedFx takes the other one for its replacement: a WLED with a new board, say.
So when a WLED is switched off, and one that LedFx doesn't have gets its address, LedFx
uses that one, and lists the first as new once it is back: change the device by hand.

Which Govee, Twinkly Squares or Zengge / MagicHome light has an address, LedFx learns
only when it searches. Until then, a light that got the address of another one gets the
colors meant for that. Then LedFx stops sending them, and the other device is offline
until its own light is found.

LedFx leaves the address alone, and only lists the new one, when:

- somebody typed a name in place of the address,
- two devices on the network answer as the same one,
- the light announces the old address too, by cable and by Wi-Fi, say,
- a Nanoleaf moved: LedFx would send its login to whatever is at the new address, or
- an Art-Net node moved: two nodes can have the same MAC address.

LedFx follows a Hue bridge too, with all its devices, when it is sure that it is the
same one, and somebody typed no name in place of its address. If it isn't sure, the
bridge is offline and the list has it as a new one: pair with it again.

When LedFx has two devices for the same light, it changes both if they had the same
address, and else neither. It also does nothing while the setting `find_devices` is off,
and with `--offline`. Give the light a fixed address in the router then.

A name such as `wled-kitchen.local` works as an address only if your computer knows
such names. LedFx never looks one up by itself: a computer that doesn't know them asks
its name server, which may be your internet provider's.

## When OpenRGB numbers its devices anew

OpenRGB numbers its devices in the order in which it finds them. When you plug one in or
out, or start OpenRGB again, a device can have another number. LedFx knows a device by
its name, its serial number and its place in the computer, and stays with it. While
OpenRGB doesn't find the device, it is offline in LedFx. When you change the number by
hand, LedFx takes the device that has this number then.

A device that you added with an older LedFx is known from its next connection on, if its
name and its number of LEDs fit one device in OpenRGB, or of several the one at its
number. Else LedFx goes by its number, as before: change the number by hand, or remove the
device and add it again. Two devices that OpenRGB describes in the same words, at the same
place, can't be told apart: they go by their order.

## Turning it off

The setting `find_devices` turns off the listening and the searches. So does the
[command line option](../launch.md) `--offline`. A search that you start yourself
still works. With the setting `scan_on_startup` on, LedFx looks for WLEDs all the same,
and adds those it finds, but not with `--offline`.
