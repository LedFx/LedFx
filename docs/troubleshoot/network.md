# Lights that stutter or lag

## What to check first

Do your lights stutter, freeze for a moment, or lag behind the music? Work through this list from
the top: the quickest things to rule out come first.

1. **Is it LedFx or the light?** Open the light. In its effect's settings, under
   **Advanced**, switch on **Show the frame rate**.
   - **LedFx draws** is far below what you set, and **Each takes** is long, such as 20 ms: the
     computer is too slow for this effect at this size. Try another effect, and see
     [The computer is too slow](#underpowered-host).
   - **LedFx draws** is far below what you set, **Each takes** is short, such as 0.2 ms, and the
     page says that LedFx gets to this effect late: something else is keeping the computer busy. See
     [LedFx is busy with something else](#busy-with-others). If the page doesn't say so, these
     numbers can't tell you why.
   - **LedFx draws** is high enough, but **The light shows** is far lower: it's the Wi-Fi or the light.
     Go on to step 2. Only a WLED reports how many it shows. For another light, compare it
     with the preview on the page: does the preview run smoothly?
   - Both are fine, but the lights don't stay in time with the music: see
     [When it doesn't look right](../settings/audio.md#when-it-doesnt-look-right).
2. **Is the Wi-Fi signal weak?** **Wi-Fi signal** is shown in the same place, as a percentage.
   WLED's own page also shows it in dBm, under **Info**: at -70 dBm or worse, such as -80, expect trouble.
   For another light, look in its app or in your router.
   Move the controller and the access point closer together, or use a cable: see
   [Better Wi-Fi](#general-network-health).
3. **Are there too many LEDs on one controller, or on one pin?** A data pin can update 500 LEDs
   about 60 times a second, and 1000 LEDs about 30 times.
   [WLED recommends](https://kno.wled.ge/features/multi-strip/) at most 512 LEDs on a pin,
   with four pins in use on an ESP32 and two on an ESP8266. For more LEDs, use more pins or
   another controller, or lower **Frames per second** in the device's settings, under
   **Advanced**. See [How many LEDs can a controller handle?](../howto/how_many_leds.md#wled-and-pixel-counts).
4. **Is LedFx sending in the best way?** For a WLED, check **How LedFx sends to WLED** in the
   device's settings, under **Advanced**.
   - **DDP** is best from WLED 0.13 on.
   - **UDP** is for an older WLED.
   - **E1.31** needs a packet for every 170 LEDs.
     [WLED recommends](https://kno.wled.ge/interfaces/e1.31-dmx/) no more than 510 LEDs with it.

   If another program sends to the same light, the two take turns, and the light flickers: see
   [Both send to the same WLED](../howto/soundswitch_dmx.md#both-send-to-the-same-wled).
5. **Are LedFx and the lights on different networks (VLANs)?** Then every picture goes through
   your router, which has to keep up. To test, move a light onto LedFx's network. If you
   keep them separate, LedFx can't find the lights, so add them by their IP address. For a WLED,
   the router has to let LedFx through to TCP port 80, and to the UDP port that it sends to:
   4048 for DDP, 21324 for UDP, 5568 for E1.31.

Does a WLED freeze and come back every few minutes? It may be restarting: see
[A WLED restarts again and again](#mdns-wled-crash-issues).

## The frame rate of an effect

Open the light. In its effect's settings, under **Advanced**, switch on **Show the frame
rate**. The page then shows:

- **LedFx draws**: how many pictures a second LedFx makes
- **The light shows**: how many of them the light actually shows. Only WLED reports this, and LedFx
  asks it every 10 seconds. The number on WLED's own page can be higher than what LedFx sends when the
  pictures arrive unevenly
- **Each takes**: how long LedFx takes to make one, and what share of the available time that is
- **Wi-Fi signal**: the light's signal, if it reports one

If one of these explains a slow light, the page tells you what to do. LedFx also writes the numbers
to its log.

(underpowered-host)=

## The computer is too slow

- Choose another effect. **Noise**, for example, takes a lot of processing on a large matrix.
- Lower **Frames per second** in the settings of the device, under **Advanced**.
- Close other programs that keep the computer busy.
- The previews on the page also use processing power. Press **Pause previews** in the menu, or lower **Most preview
  frames per second** in the settings, under **Advanced**. Your lights keep their own frame rate.

(busy-with-others)=

## LedFx is busy with something else

LedFx draws your lights one after another. A few very large lights, or one with a slow effect,
can use up the time, and then the small ones get fewer pictures too. The light that
stutters isn't the cause.

- Look at your largest lights first. **Show the frame rate**, in their effect's settings
  under **Advanced**, shows what **Each takes**. Choose another effect for the slowest, or lower
  its **Frames per second**.
- Switch off lights that you don't need right now.
- Then try what helps when [the computer is too slow](#underpowered-host).

(general-network-health)=

## Better Wi-Fi

LedFx sends a new picture to each light many times a second. A picture that gets lost on the way
isn't sent again, so the light jumps or freezes for a moment.

- **Use a cable** where you can, for the computer LedFx runs on first. Then only the lights are on Wi-Fi.
- **Move the light and the access point closer together.** The signal should be better than -70 dBm,
  such as -60. [Below -80 dBm](https://www.oscium.com/training/understanding-rssi/) Wi-Fi becomes
  unreliable.
- **Choose channel 1, 6 or 11** for 2.4 GHz in your router, whichever your neighbors use least, and a
  width of 20 MHz. Only those three
  [don't overlap](https://www.oscium.com/training/why-channels-1-6-11/). Most WLED controllers use
  2.4 GHz only.
- **Keep a WLED's Wi-Fi awake.** On its page, under **Config**, open **WiFi & Network**, which older
  versions call **WiFi Setup**. **Disable WiFi sleep** should be on. An ESP32 has it on from the
  start, an ESP8266 doesn't. The controller then
  [uses more power](https://kno.wled.ge/features/settings/).
- **Give each light a fixed IP address** in your router. If you added a light by a name such as
  `mydevice.local` and LedFx loses it, enter its IP address instead.

To watch the Wi-Fi signal and frame rate of several WLEDs over hours,
[wled2graph](https://github.com/bigredfrog/wled2graph) draws them as graphs.

(mdns-wled-crash-issues)=

## A WLED restarts again and again

Does it happen every five minutes, or every hour? Then other devices on your network may be the cause:
QuinLED found that [a lot of mDNS traffic](https://quinled.info/wled-crashes-and-reboots-every-xx-minutes-mdns/)
can crash a WLED. The traffic came mostly from Hubitat, and sometimes from Home Assistant.

On WLED's page, open **Config**, **WiFi & Network**, clear the **mDNS address** field, and restart the WLED.
LedFx then can't find it automatically any more, and its `.local` name stops working, so add it by its IP
address.

## Is it LedFx, or the connection to the light?

Two effects, under **Diagnostic**, help you find out. They ignore the music.

- **Pixels** lights one LED after another. Set **Time per step** to 0.1 seconds, and compare the
  light with its preview on the page. If the preview runs smoothly and the light doesn't, it's the
  network or the light. It also shows whether the LEDs are in the right order. On a large
  matrix, raise **LEDs per step**.
- **Metro** flashes once a second: first the whole light, then parts of it. Check whether the preview
  and the light change at the same time.

:::{warning}
**Metro** flashes. Flashing light can cause seizures in people with photosensitive epilepsy.
:::

For this, open the page on the computer LedFx runs on, so that the preview doesn't depend on the Wi-Fi.

## Only part of a long strip lights up

First check that the WLED is set to the right number of LEDs: see
[WLED](trouble.md#wled).

Are there more than 480 LEDs, and does the computer LedFx runs on use a VPN or an unusual network card? LedFx
sends 480 LEDs in a single packet of 1478 bytes. If the computer only allows smaller packets, it splits them up,
and controllers with an ESP32 or ESP8266
[don't put them back together](https://github.com/espressif/esp-idf/blob/master/components/lwip/Kconfig).
The largest size it allows is called the MTU. On your home network it should be 1500. To check it:

| System | Command |
|---|---|
| Windows, in PowerShell | `Get-NetIPInterface \| Select-Object InterfaceAlias, AddressFamily, NlMtu` |
| Linux | `ip link show` |
| macOS | `ifconfig \| grep mtu` |

To test, switch the VPN off.

## Need more help?

[Report a problem](../howto/report.md) explains where to ask, and what others need to know.
