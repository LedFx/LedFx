# Beat and note settings

These settings are on the **Audio** page, under **Advanced**. Most people never need them. If
something looks wrong, change one, and watch your lights with music you know.

## Beats

Effects such as **Bar**, **BPM Strobe** and **Keybeat2d** follow the beat.

**How to find the beat** has three choices:

- **With a small neural network (beatnn)** is best for dance music, and good for most other music. LedFx uses it
  unless you choose another one.
- **With a larger neural network (Beat This! Live)** is better for rock, pop, jazz and classical music. It uses a bit
  more of your computer: 2 to 5 percent of one processor core on a fast PC. If your computer is too slow for it, LedFx uses
  beatnn instead. Nobody has tried it on a Raspberry Pi or a Mac yet, so please
  [tell us](https://github.com/LedFx/LedFx/issues/3785) how it goes.
- **As in LedFx 2** is the older way. Try it if the lights miss the beat with the other two.

You can change it at any time. LedFx then takes a few seconds to find the beat again. Updating to
3.0.0 switches everyone from the older way to **beatnn** once. If you switch back afterwards, LedFx keeps your choice.

Apart from **Keep the beat during silence**, these settings don't change how LedFx finds the parts of a song,
such as the drop that **Drop Pulse** waits for.

**Tempo range** and **Beat effects follow** change nothing with Beat This! Live, which has its own way.

**Tempo range** helps if the lights flash twice as fast as the beat, or half as fast. LedFx expects about
120 beats a minute, so drum and bass, at 174, can look like 87, and slow hip-hop, at 85, like 170.

| Choose | For |
|---|---|
| **Automatic** | Most music |
| **Slow (90 bpm)** | Hip-hop, R&B, downtempo |
| **House (128 bpm)** | House, techno |
| **Fast (170 bpm)** | Drum and bass |
| **My own** | Anything else: type it under **Beats per minute** |

Change it back for other music. With **Fast**, for example, slow music flashes at double speed more often.

**Show beats early** helps if the lights lag behind the beat. Raise it until they match,
and lower it if they come too soon. It only shifts what follows the beat. If all the lights are too early, raise
**Delay of the lights** instead.

**Beat effects follow** chooses how LedFx keeps time between two beats:

- **Each beat** counts from the last beat it found.
- **The beat phase** stays closer to the music between beats. After many drum hits close together, it can be
  half a beat off for a few beats.

**Keep the beat during silence** is how long beat effects keep going after the sound stops. It's 2 seconds unless
you change it, so a short break in a song doesn't stop them. Raise it for music with longer breaks, up to 10 seconds.
Lower it if the lights go on for too long when the music is over. At half a second, the lowest, LedFx may not find
the beat in slow music with nothing but a drum.

## New sounds

Some effects react to each drum hit or new note.

**How to find a new sound**: **hfc** suits most music. **superflux** is a little
faster, but misses more when a lot is playing at once. **wphase** finds many sounds, but also reacts again and again
while a long chord is held. You can try the others too.

**Faster onsets** shows each new sound 40 to 60 milliseconds sooner, because LedFx doesn't wait to be sure.
**Automatic** does that wherever it helps.

## Notes

Effects such as **Pitch Spectrum** show the note that's playing.

**How to find the note**: **pyinfft** is steady, but takes a moment to follow a big jump in
the melody. **yinfft** follows immediately, but jumps around more. You can also try **yin** and
**yinfast**.

**Tolerance of the note** is how unclear a sound may be and still count as a note. It has no effect
with **pyinfft**.

LedFx uses aubio for all of this. Its documentation explains the methods for
[new sounds](https://aubio.org/doc/latest/specdesc_8h.html) and for
[notes](https://aubio.org/doc/latest/pitch_8h.html).
