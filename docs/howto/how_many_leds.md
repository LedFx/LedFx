# How many LEDs can a controller handle?

(wled-and-pixel-counts)=

The more LEDs a controller has, the fewer pictures a second it can show. LedFx sends 60 a
second unless you change that.

To see how many your light shows, check [its frame rate](../troubleshoot/network.md#the-frame-rate-of-an-effect).

## On one data pin

Most LED strips, such as those with WS2812B or SK6812 LEDs, receive their colors one LED after another
over a single wire, always at the same speed: 800,000 bits a second. An RGB LED needs 24 bits, and an RGBW LED 32.
So this is the most a pin can show:

| LEDs on the pin | RGB | RGBW |
|---|---|---|
| 300 | 111 a second | 83 a second |
| 500 | 67 | 50 |
| 600 | 56 | 42 |
| 1000 | 33 | 25 |
| 1500 | 22 | 17 |

In practice it's a little less. A faster controller doesn't help, but spreading the LEDs over more
pins does. [QuinLED](https://quinled.info/2021/03/23/max-amount-of-addressable-leds/), who makes
controllers, recommends 500 to 600 RGB LEDs on each pin.

## On one controller

The controller has its limits too. For WLED,
[its makers recommend](https://kno.wled.ge/features/multi-strip/):

| Controller | Pins | LEDs on each | LEDs in all |
|---|---|---|---|
| ESP32 | 4 | 512 | 2048 |
| ESP8266 | 2 | 512 | 1024 |

More are possible, at fewer pictures a second. These numbers are for WLED's own effects. What LedFx sends
also has to get through over the [Wi-Fi](../troubleshoot/network.md#general-network-health).

## If you have more

- Spread the LEDs over more pins, or over more controllers. LedFx can run
  [one effect across all of them](../guide/combine_devices.md).
- In the device's settings, under **Advanced**, lower **Frames per second** to the highest rate that
  the light can show: 40 for 500 RGBW LEDs or 600 RGB LEDs on a pin, 30 for 1000 RGB LEDs.
  Frames it can't show only make extra work for LedFx, the network and the controller.
- If you have an ESP8266, switch to an ESP32.
