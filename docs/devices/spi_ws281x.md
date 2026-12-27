# Raspberry Pi SPI

The **Raspberry Pi SPI (WS281x)** device drives a WS2812B strip, or an SK6812
strip with white LEDs (RGBW), that is wired straight to a Raspberry Pi. It is
made for every model, and is the one to use on a Raspberry Pi 5: the
**Raspberry Pi (WS281x)** device, which uses the `rpi_ws281x` library,
supports only the models before it.

A strip without white LEDs gets the signal of a WS2812B, which also fits a
WS2813 or WS2815. Only the SK6812 with white LEDs gets a signal of its own. An
SK6812 without them, or a first-generation WS2812, may work, but the signal is
outside the times in their data sheets.

## Wiring

| Strip | Raspberry Pi |
| --- | --- |
| Data in (DIN) | GPIO 10 (pin 19) for SPI bus 0, GPIO 20 (pin 38) for bus 1. A Pi with a 26-pin header has only bus 0 |
| Ground | A ground pin, such as pin 20, and the ground of the strip's power supply |
| 5 V | The strip's own power supply, not a pin of the Pi |

How strong the power supply has to be, and what a long strip needs: see
[A longer strip](../guide/add_a_light.md#a-longer-strip).

A strip on 5 V may not read the Pi's 3.3 V signal reliably. If colors are
wrong or flicker, put a level shifter between the two, such as a 74AHCT125.

Use bus 0 on every model before the Raspberry Pi 5. Bus 1 pauses after every
3 bytes there, so the strip may show wrong colors.

## Setup

1. Turn SPI on: run `sudo raspi-config`, then choose **Interface Options**
   and **SPI**. For bus 1, add `dtoverlay=spi1-1cs` to
   `/boot/firmware/config.txt` instead, and restart the Pi.
2. Let the user LedFx runs as use SPI, then log that user in again:

   ``` console
   $ sudo usermod -aG spi $USER
   ```

3. Install the [packages for a Raspberry Pi and uv](../installing.md#raspberry-pi-installation). Then
   install LedFx with the `spi` extra. This also adds it to a LedFx that you
   installed with uv before:

   ``` console
   $ uv tool install --python 3.12 'ledfx[spi]'
   ```

   Did you install LedFx with [our script](../installing.md#with-the-32-bit-raspberry-pi-os), as for the
   32-bit Raspberry Pi OS? Then run this instead. The script's **Update** keeps it:

   ``` console
   $ ~/.ledfx/bin/python -m pip install 'ledfx[spi]'
   ```

4. On a Raspberry Pi 3 or Zero 2, add `core_freq=250` to
   `/boot/firmware/config.txt`. On a Raspberry Pi 4, add `core_freq=500` and
   `core_freq_min=500`. Then restart the Pi. Without these settings the SPI
   clock changes with the load on the Pi, and the strip shows wrong colors. A
   Raspberry Pi 5 needs nothing.
5. In LedFx, add a device of the type **Raspberry Pi SPI (WS281x)**. Each SPI
   bus drives one strip: a second device on the same bus stays offline.

If the device stays offline, LedFx says which of these steps is missing. After
steps 2 and 3, restart LedFx. SPI turned on later is found by itself, within a
minute.

In Docker the `spidev` package is already there. Give the container the bus
and the group: `--device /dev/spidev0.0 --group-add $(getent group spi | cut -d: -f3)`.
For bus 1, the device is `/dev/spidev1.0`.

## Settings

- **Color order**: `GRB` suits most strips. If red and green are swapped, try
  `RGB`.
- **White LEDs**: **The strip has no white** for a strip without them. For an RGBW strip,
  **White stays off** leaves them dark, **White on top of the colors** adds white to the
  colors, and **White in place of mixed white** replaces the white in the colors with it. White on
  top lights all four LEDs at once: check that the power supply can take it.

## Strip length and frame rate

A strip takes about 30 us for each RGB LED and 42 us for each RGBW LED, so
its length sets the highest frame rate:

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
take a larger number: 12 bytes for each RGB LED, 16 for each RGBW LED. A
Raspberry Pi before the 5 pauses after 65532 bytes all the same: 5461 RGB or
4095 RGBW LEDs.
