# Raspberry Pi SPI

The **Raspberry Pi SPI (WS281x)** device drives a WS2812B strip, or an SK6812
strip with white LEDs (RGBW), that is wired directly to a Raspberry Pi. It works
on every model, and it's the one to use on a Raspberry Pi 5: the
**Raspberry Pi (WS281x)** device, which uses the `rpi_ws281x` library,
only supports earlier models.

A strip without white LEDs gets a WS2812B signal, which also suits a
WS2813 or WS2815. Only the SK6812 with white LEDs gets a signal of its own. An
SK6812 without white LEDs, or a first-generation WS2812, may work, but the signal's
timing is outside what their data sheets allow.

## Wiring

| Strip | Raspberry Pi |
| --- | --- |
| Data in (DIN) | GPIO 10 (pin 19) for SPI bus 0, GPIO 20 (pin 38) for bus 1. A Pi with a 26-pin header has only bus 0 |
| Ground | A ground pin, such as pin 20, and the ground of the strip's power supply |
| 5 V | The strip's own power supply, not a pin of the Pi |

For how powerful the power supply has to be, and what a long strip needs, see
[A longer strip](../guide/add_a_light.md#a-longer-strip).

A strip on 5 V may not read the Pi's 3.3 V signal reliably. If colors are
wrong or flicker, put a level shifter between the two, such as a 74AHCT125.

Use bus 0 on every model before the Raspberry Pi 5. On those models, bus 1 pauses
after every 3 bytes, so the strip may show wrong colors.

## Setup

A normal [LedFx install on any Raspberry Pi](../installing.md#raspberry-pi-installation) has everything
it needs for this.

1. Turn SPI on: run `sudo raspi-config`, then choose **Interface Options**
   and **SPI**. For bus 1, add `dtoverlay=spi1-1cs` to
   `/boot/firmware/config.txt` instead, and restart the Pi.
2. Give the user that LedFx runs as access to SPI, then log that user out and back in:

   ``` console
   $ sudo usermod -aG spi $USER
   ```

3. On a Raspberry Pi 3 or Zero 2, add `core_freq=250` to
   `/boot/firmware/config.txt`. On a Raspberry Pi 4, add `core_freq=500` and
   `core_freq_min=500`. Then restart the Pi. Without these settings the SPI
   clock changes with the load on the Pi, and the strip shows wrong colors. A
   Raspberry Pi 5 needs nothing.
4. In LedFx, add a device of the type **Raspberry Pi SPI (WS281x)**. Each SPI
   bus drives one strip: a second device on the same bus stays offline.

If the device stays offline, LedFx tells you which of these steps is missing. After
step 2, restart LedFx. If you turn SPI on later, LedFx finds it automatically within a
minute.

In Docker, give the container access to the bus and the group: `--device /dev/spidev0.0 --group-add $(getent group spi | cut -d: -f3)`.
For bus 1, the device is `/dev/spidev1.0`.

## Settings

- **Color order**: `GRB` suits most strips. If red and green are swapped, try
  `RGB`.
- **White LEDs**: **The strip has no white** for a strip without them. For an RGBW strip,
  **White stays off** leaves them dark, **White on top of the colors** adds white to the
  colors, and **White in place of mixed white** shows the white in the colors with the white LEDs instead.
  **White on top of the colors** lights all four LEDs at once, so check that the power supply can handle it.

## Strip length and frame rate

Sending to a strip takes about 30 us for each RGB LED and 42 us for each RGBW LED, so
its length limits the frame rate:

| LEDs | RGB | RGBW |
| --- | --- | --- |
| 60 | 479 fps | 352 fps |
| 300 | 108 fps | 77 fps |
| 1000 | 33 fps | 24 fps |

Linux sends at most 4096 bytes over SPI without a pause: 341 RGB LEDs, or 256
RGBW LEDs. On a longer strip the LEDs after that can flicker, and LedFx warns
about it in the log. To send up to 2730 RGB or 2048 RGBW LEDs, add
`spidev.bufsiz=32768` to the end of the line in
`/boot/firmware/cmdline.txt`, and restart the Pi. For a longer strip,
use a larger number: 12 bytes for each RGB LED, 16 for each RGBW LED. Models
before the Raspberry Pi 5 pause after 65532 bytes anyway (5461 RGB or
4095 RGBW LEDs), and LedFx doesn't warn about that.
