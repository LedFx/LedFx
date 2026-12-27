# Sound and silence

The **Audio** page has what LedFx listens to, how it hears that, and what your lights do
when the sound stops.

## Choose the input

Not sure which is yours? [Where is your music?](../guide/where_is_your_music.md) asks a few
questions and tells you.

Under **Input**, choose one of these:

- **What the computer plays.** On Windows, LedFx lists each output of the computer as an
  input too, and takes the usual one by itself. The Mac app does the same with **System
  Audio**, and macOS asks you to allow it. On Linux you direct the sound to LedFx first:
  see [below](#what-the-computer-plays).
- **A microphone or the line in** of the computer that LedFx runs on.
- **A sound server** in your home, such as Music Assistant ([Sendspin](sendspin.md)) or a
  Snapserver ([Snapcast](snapcast.md)). Press **Add a sound server**. No cable is needed,
  and the lights keep time with the speakers.

Then start an effect that reacts to sound, such as **Energy**, on a light, and play some music.
**What LedFx hears** shows how loud it is, and moves with it. Without such an effect LedFx doesn't
listen, and shows nothing there.

## When it doesn't look right

| What you see | What to do |
|---|---|
| Nothing moves | Start an effect that reacts to sound, such as **Energy**. Then choose another **Input**. Is the music playing on the computer that LedFx runs on? |
| The lights react too little | **Should the lights react more?** on the **Audio** page says what helps, and leads to your lights |
| Only the bass lights up, and other sounds stay dark | Let [quiet sounds get bright too](#when-only-the-loudest-sounds-light-up) |
| The lights move while no music plays | Raise **Loudest sound that counts as silence** |
| They stand still while the music is quiet | Lower it |
| They are ahead of the music, as with Bluetooth speakers | Raise **Delay of the lights**. 1000 is a second |
| Beat effects light too late | Raise **Show beats early**, under **Advanced** |
| They miss the beat | Try the other **How to find the beat**, or choose a **Tempo range**, both under **Advanced** |

[How LedFx finds notes and beats](../configuring.md) has more about the settings under
**Advanced**.

## When only the loudest sounds light up

In most music the bass is much louder than the high sounds. LedFx evens out how loud the
music is as a whole, so turning it up doesn't change that: with effects such as **Blocks**,
**Bands** and **Equalizer**, the parts for the quieter sounds stay dark or short.

On the **Audio** page, under **How the sound is split**, set **Quiet sounds** to **Get
bright too**. Each part of the sound then goes by its own level, and a hi-hat can light up nearly
as much as the bass. It counts for all your lights at once. It is experimental: if you
like it less, choose **Stay darker than loud ones** again.

It helps most with high sounds in music with a beat. Is it still too dark? Lower **Peak
isolation**, under **Advanced** in the same place.

## When the sound stops

Switch on **Change the lights when the sound stops**, and choose **What to do**:

- **Make the lights dark**
- **Start a scene**. **Make a warm light**, below, makes one for this: a soft, warm light for
  when nobody plays anything. You can change it like any other scene.
- **Let go of the lights**: they show their own effects, or another program. The rest goes
  dark.

**Time of silence (seconds)** is how long LedFx waits before that. When the sound is back, the
lights go on with what they did before.

To make it dark yourself, see [Lights off](../guide/lights_off.md).

## What the computer plays

### Linux

Look at the list under **Input** on the **Audio** page.

**Is there one with "monitor" in its name?** That is what an output plays. Choose the one of the output
you listen on. Newer systems have them, such as Ubuntu 26.04.

**Is there none?** Then connect the two yourself:

1. Choose **pulse** as **Input**.
2. Start an effect that reacts to sound, such as **Energy**, on a light. LedFx only listens then.
3. Install and open **PulseAudio Volume Control** (`pavucontrol`). It works with PipeWire too.
4. Under **Recording**, find **ALSA plug-in [python…]**. That is LedFx. Beside it, choose the
   **Monitor of** the output you listen on.

![PulseAudio Volume Control, where LedFx listens to the monitor of an output](../_static/audio/direct_audio_linux_2.png)

(linux-cli)=

**On a computer without a screen**, this makes what it plays the usual input:

```bash
pactl set-default-source @DEFAULT_MONITOR@
```

Choose **pulse** or **default** in LedFx. Every other program that uses the usual input then hears the
same, in place of the microphone.

This was tried on Debian 13 and Ubuntu 26.04, both with PipeWire.

### macOS

From macOS 14.2, LedFx lists **System Audio [Loopback]** among the inputs. It hears
everything the Mac plays, and you need nothing else. The LedFx app takes it by itself. macOS
asks whether LedFx may use the microphone and record the system's audio: allow both.

If the lights don't move while music plays, open **System Settings > Privacy & Security >
Screen & System Audio Recording**, and
[allow LedFx to record audio](https://support.apple.com/guide/mac-help/mchld6aa7d23/mac).
Then start LedFx again.

If you start LedFx in a terminal, macOS may not ask. Add your terminal app in the same place,
start it again, and choose **System Audio [Loopback]** as **Input**.

#### Before macOS 14.2

Install [BlackHole](https://github.com/ExistentialAudio/BlackHole), a free program that passes
sound from one app to another. Then:

1. Make a [Multi-Output Device](https://github.com/ExistentialAudio/BlackHole/wiki/Multi-Output-Device)
   of your speakers and BlackHole, and use it for the sound output. So you still hear the music.
2. On the **Audio** page of LedFx, choose **BlackHole 2ch** as **Input**.

### Windows

LedFx lists each output of the computer among the inputs, with **[Loopback]** after its name.
Choose the one you listen on.

Does the music play, but LedFx hears nothing? Some players take the output for themselves, called
[exclusive mode](https://learn.microsoft.com/windows/win32/coreaudio/loopback-recording), and
nothing else can listen then. Switch that off in the player.

Voicemeeter does the same with your speakers if its output **A1** is a **WDM** device, and LedFx
can't open their **[Loopback]**. Choose one of Voicemeeter's own inputs in LedFx instead, such as
**Voicemeeter Out B1** or **Voicemeeter Input** with **[Loopback]** after its name. Or choose the
**MME** device of your speakers as A1.
