# Lights that stutter or lag

## What to check first

Do your lights stutter, freeze for a moment, or run behind the music? Go through this from
the top: what is quickest to rule out comes first.

1. **Is it LedFx or the light?** Open the light. In the settings of its effect, under
   **Advanced**, switch on **Show the frame rate**.
   - **LedFx draws** far fewer than you set, and **Each takes** long, such as 20 ms: the
     computer is too slow for this effect at this size. Try another effect, and see
     [The computer is too slow](#underpowered-host).
   - **LedFx draws** far fewer than you set, **Each takes** little, such as 0.2 ms, and the
     page says that LedFx gets to this effect late: something else keeps the computer busy. See
     [LedFx is busy with something else](#busy-with-others). If the page doesn't say so, these
     numbers don't tell why.
   - **LedFx draws** enough, but **The light shows** far fewer: it is the Wi-Fi or the light.
     Go on with step 2. Only a WLED tells how many it shows. For another light, compare it
     with the preview on the page: does that run smoothly?
   - Both are fine, but the lights don't keep time with the music: see
     [Sound and silence](../settings/directing_audio.md#when-it-doesnt-look-right).
2. **Is the Wi-Fi signal weak?** **Wi-Fi signal** is in the same place, in percent. WLED's own
   page has it in dBm too, under **Info**: at -70 dBm or worse, such as -80, expect trouble.
   For another light, look in its app or in your router.
   Bring the controller and the access point closer together, or use a cable: see
   [Better Wi-Fi](#general-network-health).
3. **Are there too many LEDs on one controller, or on one pin?** A data pin can show 500 LEDs
   about 60 times a second, and 1000 LEDs about 30 times.
   [WLED recommends](https://kno.wled.ge/features/multi-strip/) at most 512 LEDs on a pin,
   with four pins in use on an ESP32 and two on an ESP8266. For more LEDs, use more pins or
   another controller, or lower **Frames per second** in the settings of the device, under
   **Advanced**. See [WLED and pixel counts](../howto/tips.md#wled-and-pixel-counts).
4. **Does LedFx send in the best way?** For a WLED, look at **How LedFx sends to WLED** in the
   settings of the device.
   - **DDP** is best from WLED 0.13 on.
   - **UDP** is for an older WLED.
   - **E1.31** needs a packet for every 170 LEDs.
     [WLED recommends](https://kno.wled.ge/interfaces/e1.31-dmx/) no more than 510 LEDs with it.

   If another program sends to the same light, the two take turns, and it flickers: see
   [Both send to the same WLED](../howto/soundswitch_dmx.md#both-send-to-the-same-wled).
5. **Are LedFx and the lights in different networks (VLANs)?** Then every picture goes through
   your router, which has to keep up. Put a light into LedFx's network for a test. If you
   keep them apart, LedFx doesn't find the lights: add them by their IP address. For a WLED,
   the router has to let LedFx through to TCP port 80, and to the UDP port that it sends to:
   4048 for DDP, 21324 for UDP, 5568 for E1.31.

Does a WLED freeze and come back every few minutes? It may be restarting: see
[A WLED restarts again and again](#mdns-wled-crash-issues).

## The frame rate of an effect

Open the light. In the settings of its effect, under **Advanced**, switch on **Show the frame
rate**. The page then shows:

- **LedFx draws**: how many pictures a second LedFx makes
- **The light shows**: how many the light gets to show. Only WLED tells, and LedFx
  asks it every 10 seconds. The number on WLED's own page can be higher than what LedFx sends, when the
  pictures reach it unevenly
- **Each takes**: how long LedFx needs for one, and how much of the time it has that is
- **Wi-Fi signal**: of the light, if it tells

If one of them is the reason for a slow light, the page says what to do. LedFx writes the numbers
to its log, too.

(underpowered-host)=

## The computer is too slow

- Choose another effect. **Noise**, for example, takes a lot of work on a large matrix.
- Lower **Frames per second** in the settings of the device, under **Advanced**.
- Close other programs that keep the computer busy.
- The previews on the page take work too. Press **Pause previews** in the menu, or lower **Most preview
  frames per second** in the settings, under **Advanced**. Your lights keep their own frame rate.

(busy-with-others)=

## LedFx is busy with something else

LedFx draws your lights one after another. A few very large lights, or one with an effect that
takes long, can use up the time, and then the small ones get fewer pictures too. The light that
stutters is not the cause.

- Look at your largest lights first. **Show the frame rate**, in the settings of their effect
  under **Advanced**, tells what **Each takes**. Choose another effect for the slowest, or lower
  its **Frames per second**.
- Switch off lights that you don't need now.
- Then try what helps when [the computer is too slow](#underpowered-host).

(general-network-health)=

## Better Wi-Fi

LedFx sends a new picture to each light many times a second. A picture that gets lost on the way
isn't sent again: the light jumps, or stands still for a moment.

- **Use a cable** where you can, for LedFx's computer first. Then only the lights are on Wi-Fi.
- **Bring the light and the access point closer together.** The signal should be better than -70 dBm,
  such as -60. [Below -80 dBm](https://www.oscium.com/training/understanding-rssi/) Wi-Fi becomes
  unreliable.
- **Choose channel 1, 6 or 11** for 2.4 GHz in your router, whichever your neighbors use least, and a
  width of 20 MHz. Only those three
  [don't overlap](https://www.oscium.com/training/why-channels-1-6-11/). Most WLED controllers use
  2.4 GHz only.
- **Keep the Wi-Fi of a WLED awake.** On its page, under **Config**, open **WiFi & Network**, which older
  versions call **WiFi Setup**. **Disable WiFi sleep** should be on. On an ESP32 it is from the start,
  on an ESP8266 it isn't. The controller then
  [uses more power](https://kno.wled.ge/features/settings/).
- **Give each light a fixed IP address** in your router. If you added a light by a name such as
  `mydevice.local` and LedFx loses it, put in its IP address.

To watch the Wi-Fi and the frame rate of several WLEDs over hours,
[wled2graph](https://github.com/bigredfrog/wled2graph) draws them as a graph.

(mdns-wled-crash-issues)=

## A WLED restarts again and again

Does it happen every five minutes, or every hour? Then other devices in your network may be the reason:
QuinLED found that [a lot of mDNS traffic](https://quinled.info/wled-crashes-and-reboots-every-xx-minutes-mdns/)
can crash a WLED. It came mostly from Hubitat, and sometimes from Home Assistant.

On WLED's page, open **Config**, **WiFi & Network**, empty the field **mDNS address**, and restart the WLED.
LedFx then no longer finds it by itself, and its `.local` name stops working: add it by its IP
address.

## Is it LedFx, or the way to the light?

Two effects help you to see it. They ignore the music. They are under **Diagnostic**.

- **Pixels** lights one LED after the other. Set **Time per step** to 0.1 seconds, and compare the
  light with its preview on the page. If the preview runs smoothly and the light doesn't, it is the
  network or the light. It also shows whether the LEDs are in the right order. On a large
  matrix, raise **LEDs per step**.
- **Metro** flashes once a second: first the whole light, then parts of it. Look whether the preview
  and the light change at the same time.

:::{warning}
**Metro** flashes. Flashing light can cause seizures in people with photosensitive epilepsy.
:::

Open the page on LedFx's own computer for this, so that the preview doesn't depend on the Wi-Fi.

## Only a part of a long strip lights up

First look whether the WLED knows all its LEDs: see
[WLED](trouble.md#wled).

Are there more than 480 LEDs, and LedFx's computer uses a VPN or an unusual network card? LedFx sends 480
LEDs in one packet of 1478 bytes. If the computer allows only smaller packets, it cuts them up, and
controllers with an ESP32 or ESP8266
[don't put them together again](https://github.com/espressif/esp-idf/blob/master/components/lwip/Kconfig).
The size it allows is called MTU. For your home network it should be 1500. To see it:

| System | Command |
|---|---|
| Windows, in PowerShell | `Get-NetIPInterface \| Select-Object InterfaceAlias, AddressFamily, NlMtu` |
| Linux | `ip link show` |
| macOS | `ifconfig \| grep mtu` |

Switch the VPN off for a test.

## Need more help?

[Report a problem](../howto/report.md) says where to ask, and what others need to know.
