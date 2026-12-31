# Choose what LedFx listens to

The **Audio** page covers what LedFx listens to, how it hears it, and what your lights do
when the sound stops.

## Choose the input

Not sure which is yours? [Where is your music?](../guide/where_is_your_music.md) asks a few
questions and tells you.

Under **Input**, choose one of these:

- **What the computer is playing.** On Windows, LedFx also lists each of the computer's outputs as an
  input, and picks the default one automatically. The Mac app does the same with **System
  Audio**, and macOS asks you to allow it. On Linux, you route the sound to LedFx first:
  see [below](#what-the-computer-is-playing).
- **A microphone or the line in** of the computer that LedFx runs on.
- **A sound server** in your home, such as Music Assistant ([Sendspin](sendspin.md)) or a
  Snapserver ([Snapcast](snapcast.md)). Press **Add a sound server**. No cable is needed,
  and the lights keep time with the speakers.

Then start an effect that reacts to sound, such as **Energy**, on a light, and play some music.
**What LedFx hears** shows how loud the sound is, and moves with it. Without such an effect, LedFx doesn't
listen, and shows nothing there.

## When it doesn't look right

| What you see | What to do |
|---|---|
| Nothing moves | Start an effect that reacts to sound, such as **Energy**. Then choose another **Input**. Is the music playing on the computer that LedFx runs on? |
| The lights don't react enough | **Should the lights react more?** on the **Audio** page explains what helps, and takes you to your lights |
| Only the bass lights up, and other sounds stay dark | Let [quiet sounds get bright too](#when-only-the-loudest-sounds-light-up) |
| The lights move while no music is playing | Raise **Loudest sound that counts as silence** |
| They stand still while the music is quiet | Lower it |
| They're ahead of the music, as with Bluetooth speakers | Raise **Delay of the lights**. 1000 is a second |
| Beat effects light up too late | Raise **Show beats early**, under **Advanced** |
| They stop during a break in a song | Raise **Keep the beat during silence**, under **Advanced** |
| They miss the beat | Try the other choice for **How to find the beat**, or choose a **Tempo range**, both under **Advanced** |

[Beat and note settings](beats_and_notes.md) explains more about the settings under
**Advanced**.

## When only the loudest sounds light up

In most music, the bass is much louder than the high sounds. LedFx evens out the overall
volume, so turning the music up doesn't change that: with effects such as **Blocks**,
**Bands** and **Equalizer**, the parts for the quieter sounds stay dark or short.

On the **Audio** page, under **How the sound is split**, set **Quiet sounds** to **Get
bright too**. Each part of the sound is then judged by its own level, and a hi-hat can light up nearly
as much as the bass. It applies to all your lights at once. It's experimental: if you
don't like it, choose **Stay darker than loud ones** again.

It helps most with high sounds in music with a beat. Still too dark? Lower **Peak
isolation**, under **Advanced** in the same place.

## When the sound stops

Switch on **Change the lights when the sound stops**, and choose **What to do**:

- **Make the lights dark**
- **Start a scene**. **Make a warm light**, below, creates one for this: a soft, warm light for
  when nothing is playing. You can change it like any other scene.
- **Stop sending to the lights**, so WLED or another program can control them. The rest go
  dark.

**Time of silence (seconds)** is how long LedFx waits before doing it. When the sound comes back, the
lights carry on with what they were doing before.

To switch the lights off yourself, see [Lights off](../guide/lights_off.md).

## What the computer is playing

### Linux

Look at the list under **Input** on the **Audio** page.

**Is there one with "monitor" in its name?** It captures what an output is playing. Choose the one for the output
you listen on. Newer systems, such as Ubuntu 26.04, have them.

**None there?** Then connect them yourself:

1. Choose **pulse** as **Input**.
2. Start an effect that reacts to sound, such as **Energy**, on a light. LedFx only listens while one is running.
3. Install and open **PulseAudio Volume Control** (`pavucontrol`). It works with PipeWire too.
4. Under **Recording**, find **ALSA plug-in [python…]**. That's LedFx. Next to it, choose the
   **Monitor of** the output you listen on.

![PulseAudio Volume Control, where LedFx listens to the monitor of an output](../_static/audio/direct_audio_linux_2.png)

(linux-cli)=

**On a computer without a screen**, this makes what the computer plays the default input:

```bash
pactl set-default-source @DEFAULT_MONITOR@
```

Choose **pulse** or **default** in LedFx. Every other program that uses the default input then hears
it too, instead of the microphone.

This has been tested on Debian 13 and Ubuntu 26.04, both with PipeWire.

### macOS

From macOS 14.2 on, LedFx lists **System Audio [Loopback]** among the inputs. It hears
everything the Mac plays, and you don't need anything else. The LedFx app picks it automatically. macOS
asks whether LedFx can use the microphone and record the system's audio: allow both.

If the lights don't move while music is playing, open **System Settings > Privacy & Security >
Screen & System Audio Recording**, and
[allow LedFx to record audio](https://support.apple.com/guide/mac-help/mchld6aa7d23/mac).
Then restart LedFx.

If you start LedFx in a terminal, macOS may not ask. Add your terminal app in the same place,
restart it, and choose **System Audio [Loopback]** as **Input**.

#### Before macOS 14.2

Install [BlackHole](https://github.com/ExistentialAudio/BlackHole), a free program that passes
sound from one app to another. Then:

1. Create a [Multi-Output Device](https://github.com/ExistentialAudio/BlackHole/wiki/Multi-Output-Device)
   from your speakers and BlackHole, and use it as the sound output. That way you still hear the music.
2. On LedFx's **Audio** page, choose **BlackHole 2ch** as **Input**.

### Windows

LedFx lists each of the computer's outputs among the inputs, with **[Loopback]** after its name.
Choose the one you listen on.

Is the music playing, but LedFx hears nothing? Some players take over the output, which is called
[exclusive mode](https://learn.microsoft.com/windows/win32/coreaudio/loopback-recording), and
then nothing else can listen. Switch that off in the player.

Voicemeeter does the same with your speakers if its output **A1** is a **WDM** device, so LedFx
can't open their **[Loopback]**. Choose one of Voicemeeter's own inputs in LedFx instead, such as
**Voicemeeter Out B1** or **Voicemeeter Input** with **[Loopback]** after its name. Or choose your
speakers' **MME** device as A1.
