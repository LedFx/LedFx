# How many LEDs can a controller take?

(wled-and-pixel-counts)=

The more LEDs there are on a controller, the fewer pictures it can show in a second. LedFx sends 60 a
second unless you change that.

To see how many your light shows, look at [its frame rate](../troubleshoot/network.md#the-frame-rate-of-an-effect).

## On one data pin

Most LED strips, such as those with WS2812B or SK6812 LEDs, take their colors one after the other
over one wire, always at the same speed: 800,000 bits a second. An RGB LED needs 24 bits, and an RGBW LED 32.
So this is the most that a pin can show:

| LEDs on the pin | RGB | RGBW |
|---|---|---|
| 300 | 111 a second | 83 a second |
| 500 | 67 | 50 |
| 600 | 56 | 42 |
| 1000 | 33 | 25 |
| 1500 | 22 | 17 |

It is a little less in practice. A faster controller doesn't help. Dividing the LEDs over more
pins does. [QuinLED](https://quinled.info/2021/03/23/max-amount-of-addressable-leds/), who makes
controllers, recommends 500 to 600 RGB LEDs on each.

## On one controller

The controller has its limits too. For WLED,
[its makers recommend](https://kno.wled.ge/features/multi-strip/):

| Controller | Pins | LEDs on each | LEDs in all |
|---|---|---|---|
| ESP32 | 4 | 512 | 2048 |
| ESP8266 | 2 | 512 | 1024 |

More are possible, at fewer pictures a second. They count for WLED's own effects. What LedFx sends
also has to arrive over the [Wi-Fi](../troubleshoot/network.md#general-network-health).

## If you have more

- Divide the LEDs over more pins, or over more controllers. LedFx can run
  [one effect across all of them](virtuals.md).
- Lower **Frames per second** in the settings of the device, under **Advanced**, to the highest one that
  the light can show: 40 for 500 RGBW LEDs or 600 RGB LEDs on a pin, 30 for 1000 RGB LEDs.
  What it can't show is only work for LedFx, the network and the controller.
- With an ESP8266, change to an ESP32.
