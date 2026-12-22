# Configuration

## Audio analysis options - pitch method and onset method

Caution: The defaults are default for a reason!

(Developer) documentation describing the available onset and pitch methods is available here:
- [Onset method](https://aubio.org/doc/latest/specdesc_8h.html)
- [Pitch method](https://aubio.org/doc/latest/pitch_8h.html)

The `schmitt` and `specacf` pitch methods are no longer offered, and a saved
config that uses either loads as `yinfft`.

The `superflux` onset method is not in aubio's own documentation. It is
log-mel spectral flux with a maximum filter (SuperFlux, Böck and Widmer
2013), computed causally, and always runs with a 4096-sample window. It
reports onsets sooner than `hfc` but misses more of them in full mixes. For
faster onsets on most music, use `hfc`, with `onset_low_latency` on `auto`
(the default) or `on`.

`onset_low_latency` picks how onsets are confirmed: `on` reports each onset
on the frame of its peak, 40-60 ms sooner, and `off` waits a few frames to
confirm it. `auto` (the default) is on for every method except `energy`
and `wphase`, which gain nothing from it, as in aubio-ledfx 0.6.0. With it
on, `hfc` scores an F of 0.68 (reports within 50 ms) on annotated drums,
guitar, piano and voice, against 0.28 with it off. With it on,
LedFx raises the detection threshold for each method and window, so that
sustained pads and strings do not set off onsets.

The `pyinfft` pitch method (the default) is not in aubio's own
documentation. It is probabilistic YIN (pYIN, Mauch and Dixon 2014) on top
of `yinfft`, computed causally: it follows the most likely note over time,
so it jumps between notes far less often on music, but takes a few hundred
milliseconds to follow a leap of an octave or more. It reports no pitch when
it judges a frame unvoiced, and `pitch_tolerance` has no effect on it.
`yinfft`, the default before, follows leaps at once but reports a pitch for
many frames with no note in them. A saved config keeps the pitch method it
has.

## Tempo method, range and beat oscillator

`tempo_method` picks how beats are found:

- `default`: aubio's beat tracker.
- `beatnn`: the same tracker, led by a small neural network that hears beats.
  It follows most music better, but some songs worse, so try it on yours. The
  settings page offers it only where the installed aubio-ledfx has it: 1.0.0
  and later, which LedFx requires.

A change starts a new beat tracker, which takes a few seconds to find the beat
again. A config that names a method the installed aubio-ledfx does not have
keeps it, and LedFx uses `default` and logs an error.

`tempo_range` tells the beat tracker what tempo to expect. aubio prefers
tempos near 120 bpm, so music far from it can be followed at double or half
speed: 85 bpm hip-hop as 170, or 174 bpm drum and bass as 87.

| `tempo_range` | Centre | For |
|---|---|---|
| `auto` (default) | 120 bpm | aubio's own preference; nothing is changed |
| `slow` | 90 bpm | hip-hop, R&B, downtempo |
| `house` | 128 bpm | house, techno |
| `fast` | 170 bpm | drum and bass; pick it if drum and bass flashes at half speed on `auto` |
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

`beat_advance_ms` (0-200, default 0) shows beats that many milliseconds early,
to make up for the time LedFx and your LEDs take to light them. It moves the
beats, the beat phase and the bar position that beat effects follow; the tempo
stays the same, and onsets, volume beats and the melbanks do not move.

- `0` is off: beats show when the tracker finds them.
- About 26 ms was measured for LedFx plus a 16x16 WLED matrix, on a test rig
  without a camera. The time your audio takes to reach LedFx was not measured,
  and other devices and networks differ.
- So tune it by eye: raise it while beat effects light late, and lower it when
  they light before the beat. A change applies at once, without losing the
  beat.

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
