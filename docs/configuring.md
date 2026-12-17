# Configuration

## Audio analysis options - pitch method and onset method

Caution: The defaults are default for a reason!

(Developer) documentation describing the available onset and pitch methods is available here:
- [Onset method](https://aubio.org/doc/latest/specdesc_8h.html)
- [Pitch method](https://aubio.org/doc/latest/pitch_8h.html)

## Tempo range and beat oscillator

These need aubio-ledfx 0.5.0 or later. With an older aubio-ledfx, LedFx logs a
warning once and carries on as before.

`tempo_range` tells the beat tracker what tempo to expect. aubio prefers
tempos near 120 bpm, so music far from it can be followed at double or half
speed: 85 bpm hip-hop as 170, or 174 bpm drum and bass as 87.

| `tempo_range` | Centre | For |
|---|---|---|
| `auto` (default) | 120 bpm | aubio's own preference; nothing is changed |
| `slow` | 90 bpm | hip-hop, R&B, downtempo |
| `house` | 128 bpm | house, techno |
| `fast` | 170 bpm | drum and bass |
| `custom` | `tempo_bpm` (50-220) | anything else |

A centre on the wrong side moves the error the other way: `fast` reads 90 bpm
music at double speed more often. A change applies within about a second,
without restarting the audio or losing the beat.

`beat_oscillator_source` picks what moves the beat and bar oscillators that
beat effects (Bar, Multicolor Bar, Strobe, Keybeat and others) follow:

- `beats` (default): counts each beat the tracker reports and, between
  beats, runs on at the last tempo.
- `phase`: aubio's beat phase, updated every audio frame. It follows the
  music more closely between beats, but a beat no longer starts on exactly
  the frame the tracker reports it, which effects that also react to that
  report (Multicolor Bar's wipe mode) can show. After a dense drum fill the
  phase can turn half a beat and sit off the beat for 4-5 beats (about
  2.5 s) before it comes back. Until a tempo is found, and in silence,
  `beats` takes over.

## Firmware Specific

Once you have LedFx installed, it's time to add some devices! Make sure
you have a device with appropriate firmware for integration with LedFx.

Open the LedFx UI and navigate to the 'Device Management' page. Click
the "Add Device" button at the top right of the web page. Add the
device using the following configuration based on your firmware:

- [ESPixelStick](https://github.com/forkineye/ESPixelStick)

  - Add the device as an E1.31 device.
  - The default E1.31 settings should work fine.

- [Scott's Audio Reactive Firmware](https://github.com/scottlawsonbc/audio-reactive-led-strip)

  - Add the device as a UDP device.
  - Click 'Additional Properties' and check the 'Include Indexes' box.


- [WLED](https://github.com/Aircoookie/WLED)

  - **Auto-configuration of WLED Devices:**

    - WLED devices are now auto-configured in LedFx.
    - In most cases, you will not have to change any settings.
    - LedFx now defaults to DDP protocol for WLED devices. It has better latency and no pixel count limits.
    - If you are using an older version of WLED prior to 0.13, you may need to manually change the supported protocol on the WLED device to DDP or fall back to UDP on ledfx.

  - **Manual Configuration:**

    - **Add WLED as DDP Device: Preferred Method**

      - If your WLED version is prior to 0.13:

        - Enable DDP support from the 'Sync Settings' page on the WLED web-interface and reboot WLED.

      - For all versions:

        - Enter the name and IP address.
        - Enter the total number of pixels.
        - Click Submit.

    - **Add WLED as UDP Device:**

      - Enter the name for your device and its IP address.
      - Enter 21324 for the port.
      - Enter the total number of pixels.
      - Click "Show More" and enter 02 for "Data Prefix".
      - Click Submit.

    - **Add WLED as E1.31 Device:**

      - If your WLED version is prior to 0.13:

        - Enable E1.31 support from the 'Sync Settings' page on the WLED web-interface and reboot WLED.

      - For all versions:

        - Enter the name and IP address.
        - Enter the total number of pixels.
        - Click Submit.
