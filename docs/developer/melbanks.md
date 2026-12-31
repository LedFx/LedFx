# Melbanks

A melbank adds up the spectrum of a block of sound in bands. The bands are narrow
in the bass and wide in the highs, much as people hear. Effects read these bands,
not the spectrum.

- `ledfx/effects/melbank.py`: `Melbank` is one of them, `Melbanks` the set that
  LedFx runs.
- `ledfx/effects/audio.py`: `AudioAnalysisSource` feeds the set, and
  `AudioReactiveEffect` gives an effect its part of it.

## From the sound to the bands

For each block, 60 times a second:

1. The sound is resampled to `MIC_RATE` (30 kHz). At a lower rate, the steps of the
   same FFT are finer.
2. `pre_emphasis_filter` turns the bass down. It is the loudest part of most music,
   and would hide the rest.
3. An FFT of `FFT_SIZE` samples gives steps of 7.3 Hz. Bass notes are only a few Hz
   apart, so a shorter FFT would mix them. The price is a window of 137 ms.
4. Each melbank adds up its bands, [scales them](#normalization) and
   [smooths them](#filtering).

While the volume is not above the audio setting `min_volume`, every band is 0 and no
melbank is computed.

`FFT_SIZE`, `MIC_RATE` and what follows from them can't be changed alone. Stored
configs hold `audio.fft_size`, which has to be the same as `FFT_SIZE`, or the
filterbank refuses the spectrum. The 15000 Hz are also written out as limits in
`ledfx/configuration/models.py`.

## The melbanks LedFx runs

There are three by default. All begin at 20 Hz and have 24 bands, so the one that
ends lowest has the finest bands:

| Melbank | Range | Lowest bands, apart | Highest bands, apart |
|---|---|---|---|
| 0 | 20 to 350 Hz | 9 Hz | 19 Hz |
| 1 | 20 to 2000 Hz | 23 Hz | 187 Hz |
| 2 | 20 to 15000 Hz | 45 Hz | 2300 Hz |

`Melbank.melbank_frequencies` has the center of each band.

All effects share the one set, so more lights don't cost more analysis.

Some code reads a melbank by its place, so there are at least three
(`MIN_MELBANKS`), and their order matters:

- **The first**: `volume_beat_now()`.
- **The third**: `beat_power()`, `bass_power()`, `lows_power()`, `mids_power()` and
  `high_power()`.
- **The last**: the spectrum that clients watch, the `graph_update` event (in
  developer mode there is one for each melbank) and the sound that LedFx sends to
  WLEDs (`ledfx/wled_sound.py`).

## How effects read melbanks

```python
bands = self.melbank(filtered=False, size=self.pixel_count)
```

`melbank()` chooses by the frequency range of the virtual (`frequency_min`,
`frequency_max`):

1. It takes the first melbank that reaches up to `frequency_max`, or the last one if
   none does.
2. It takes the bands with their center in the range, and always at least one. A
   range above the highest band gets that band.
3. With `size`, it interpolates them to that many values.

`melbank_thirds()` splits the same bands into lows, mids and highs, at 20% and 50% of
their number.

- An effect that calls either sets `USES_MELBANK_RANGE = True`. It is
  `uses_melbank_range` in the schemas, and tells clients whether the frequency range of
  the light matters.
- The array is the effect's own, and it may write to it. But a second call with the
  same arguments in the same block returns the same array.
- What the choice depends on is cached in the effect. Whoever changes the range of a
  virtual calls `frequency_range_changed()`, which is safe from any thread. Don't call
  `clear_melbank_freq_props()` for that: it needs the effect's lock.

### Computed while read

LedFx computes these only while something reads them:

| Analysis | Read through | When nothing has read it for 240 blocks (4 s) |
|---|---|---|
| each melbank | `melbank()`, `melbank_thirds()`, `Melbanks.want()` | computed for every fourth block, so that its gain follows the music |
| band powers | `beat_power()`, `bass_power()`, `lows_power()`, `mids_power()`, `high_power()` | not computed |
| pitch | `pitch()` | not computed |
| volume beat | `volume_beat_now()` | not computed |
| held notes, song sections | `held_notes()`, `sections()` | not computed |

The drums (`drums()` and what reads it) stop after 1 s without a read.

The song sections need the beats that their model learned from: those of aubio's
`specflux`. If the lights' beat tracker doesn't find the same ones, LedFx runs a
second tracker for the sections, also only while something reads them.

A read brings the value up to the current block. Two need a moment after a
break: `volume_beat_now()` reports no beat until it has 0.2 s of history, and
`pitch()` is right once 8 blocks have passed.

A melbank that nothing reads can be 3 blocks old. So read it with `self.melbank()`,
not from `self.audio.melbanks.melbanks`. Code that needs the arrays themselves calls
`self.audio.melbanks.want(index)` before every read. All reads belong on
the audio thread, or on a drawing thread that holds the `block_lock` of the audio: an effect's in `audio_data_updated()`, which runs for each block.

## Normalization

`peak_isolation` raises each band to a power, so that loud bands stand out: 0 changes
nothing, and the default 0.4 nearly squares them. The power goes to infinity at 1, so
0.99 is the most.

`normalization` chooses how the bands are scaled to one another. On the **Audio** page it is
**Quiet sounds**, under **How the sound is split**:

- `gain` (the default) divides all bands by one gain. The gain follows the loudest
  band up at once, but moves only 1% of the way down with each block. So after the
  music gets 30 dB quieter, the bands stay below a tenth of their level for more than
  7 s. Loud bass also keeps quiet high bands dark.
- `pcen` (experimental) gives each band the larger of two values: what `gain` would
  give it, and `aubio.pcen`, which divides the band by its own average over
  `pcen_time_constant` seconds. The first keeps loud bands above quiet ones, and
  keeps the bass pulse that `volume_beat_now()` needs.

This is how they compare on the test signal `_drop_signal` in
`tests/test_melbank_pcen.py`, which has kicks, hi-hats and a passage that is 30 dB
quieter:

| | `gain` | `pcen`, 0.4 s | `pcen`, 0.2 s |
|---|---|---|---|
| Highest hi-hat band against the highest kick band | 0.12 | 0.67 | 0.60 |
| Average of the bands back at half its level, after the music got quieter | not within 8 s | 2.4 s | 1.4 s |
| Highest average of the bands as the music is loud again, against the usual | 1.5 | 3.2 | 2.1 |

The last row is the price of `pcen`: for about half a second after the music gets much
louder, the bands read high.

## Filtering

Each melbank smooths its bands in two steps:

- `mel_smoothing` lets a band rise at once and fall within a few blocks.
  `filtered=False` gives this, so it is not the bare spectrum either.
- For `filtered=True`, a slow average of the band (`common_filter`) is taken off, and
  `diff_filter` makes the fall slower. This shows what is new in the sound: a tone
  that is held fades out in a few seconds.

## Settings

The settings are `melbanks` and `melbank_collection` in the config
(`MelbanksConfig` and `MelbankConfig` in `ledfx/configuration/models.py`). A change of
`melbanks` builds a new set, which the audio thread takes at its next block. While
LedFx runs, nothing else changes the bands.

:::{warning}
`melbank_collection` goes before `melbanks.max_frequencies`. LedFx fills the
collection in from `max_frequencies` when it first builds the melbanks, and stores it.
A change of `max_frequencies` builds a collection that LedFx filled in again. One
written by hand stays, until it is emptied (`[]`).
:::

- A change of `melbank_collection` counts from the next start of LedFx, or from the
  next change of `melbanks`.
- `melbanks.min_frequency` does nothing. The bands start at 20 Hz, or where
  `melbank_collection` says.
- With many bands in a small range, some are narrower than a step of the FFT and
  would stay dark. `fill_empty_bands` fills them from the bands beside them.

### Coefficient types

`coeffs_type` is the formula that spreads the bands. It decides mainly how many go to
the bass. Of 24 bands from 20 to 15000 Hz, `matt_mel` (the default) has 5 below
350 Hz, `scott` and `scott_mel` have 4, `bark` and `htk` 3, `mel` and `triangle` 2.

A new type needs:

- a branch in `Melbank.__init__`, which also decides whether the bands are made equally
  high;
- a choice in `pre_emphasis_filter`: `matt_mel` and `scott_mel` don't make their bands
  equally high, so the bass needs a stronger cut there;
- its name in `MelbanksConfig.coeffs_type`, and a label in
  `ledfx/configuration/labels.py`.

`slaney`, `fixed` and `fixed_simple` are in `Melbank`, but can't be chosen. They have a
number of bands of their own, and `Melbanks` makes its arrays for `samples` bands.
