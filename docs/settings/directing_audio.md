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

Play some music. **What LedFx hears** shows how loud it is, and moves with it.

## When it doesn't look right

| What you see | What to do |
|---|---|
| Nothing moves | Choose another **Input**. Is the music playing on the computer that LedFx runs on? |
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

Tested on Ubuntu 20.10 64-bit

**Requirements**

-   [PulseAudio](https://www.freedesktop.org/wiki/Software/PulseAudio/?)
-   [PulseAudio Volume
    Control](https://freedesktop.org/software/pulseaudio/pavucontrol/)

**Instructions**

-   On the **Audio** page of LedFx, choose \"pulse\" as **Input**

-   In PulseAudio Volume Control under \"Recording\", choose \"ALSA
    plug-in\" and set \"Capture from\" to the audio stream you want to
    capture (e.g. \"Monitor of Built-in Audio Analog Stereo\")

![image](../_static/audio/direct_audio_linux_2.png)

### Linux CLI

Tested on Ubuntu 20.10 64-bit, Raspberry Pi OS (32 and 64-Bit)

**Requirements**

-   [PulseAudio](https://www.freedesktop.org/wiki/Software/PulseAudio/?)
-   [Pulsemixer](https://github.com/GeorgeFilipkin/pulsemixer/)

**Instructions**

-   On the **Audio** page of LedFx, choose \"pulse\" as **Input**

-   In **Pulsemixer** under **"F1 Output",** choose your audio application and move it to output stream you want to listen on (e.g."Built-in Audio Digital Stereo")

![image](../_static/audio/direct_audio_linux_cli_out.png)

-   In **Pulsemixer** under **"F2 Input"**, choose "python" and move it to the audio stream you want to capture (e.g. "Monitor of Built-in Audio Digital Stereo")

![image](../_static/audio/direct_audio_linux_cli_in.png)

### macOS

From macOS 14.2, LedFx lists **System Audio \[Loopback\]** among the inputs. It hears
everything the Mac plays, and you need nothing else. The LedFx app takes it by itself. macOS
asks whether LedFx may use the microphone and record the system's audio: allow both.

If the lights don't move while music plays, open **System Settings > Privacy & Security >
Screen & System Audio Recording**, and turn on LedFx under **System Audio Recording Only**.
Then start LedFx again.

If you start LedFx in a terminal, macOS may not ask. Add your terminal app in the same place,
start it again, and choose **System Audio \[Loopback\]** as **Input**.

#### Before macOS 14.2

Tested on macOS Catalina 10.15.7

**Requirements**

-   [BlackHole](https://github.com/ExistentialAudio/BlackHole)

**Instructions**

-   In Audio MIDI Setup, create a [Multi Output
    Device](https://github.com/ExistentialAudio/BlackHole/wiki/Multi-Output-Device)

![image](../_static/audio/directing_audio_macos_1.png)

-   In Audio MIDI Setup, choose \"BlackHole 2ch\" and set it as
    \"Input\"

![image](../_static/audio/directing_audio_macos_2.png)

-   On the **Audio** page of LedFx, choose \"BlackHole 2ch\" as
    **Input**

**Alternatives**

-   [Loopback](https://rogueamoeba.com/loopback/): Can direct the audio
    output of individual applications but requires expensive license to
    run more than 20 minutes.

### Windows

Tested on Windows 10 (21H2)

You rarely need this: LedFx lists each output of the computer among the inputs, with
\[Loopback\] after its name. If yours is missing there, use one of these.

**Stereo Mix (analog output)**

-   Follow the instructions described in the link to ensure the \"Stereo
    Mix\" Device is available: <https://thegeekpage.com/stereo-mix/>
-   The result should be something like:

![image](../_static/audio/directing_audio_win10_1.png)

-   Once the device is set as \"Default Device\" (right-click, Set as
    Default Device), all generated analog sound from the PC should be
    \"mixed\" into this input device and LedFx should work
    appropriately.
-   *If your current setup uses a digital output (e.g.: HDMI), \"Stereo
    Mix\" won\'t capture sound and an external tool needs to be used.*
    An example configuration is described below.

**External Tool (digital output)**

-   Using digital outputs, an external tool such as
    <https://vb-audio.com/Voicemeeter/banana.htm> is needed. Other
    \"virtual devices/cables\" applications should work similarly.
-   Once the tool is installed, set the tool\'s playback device as
    default:

![image](../_static/audio/directing_audio_win10_2.png)

-   Set the matching \"Recording\" device as default:

![image](../_static/audio/directing_audio_win10_3.png)

-   And if you want to still listen to the audio on the digital output,
    you can use the set the \"Listen\" device on the \"Recording\" input
    (right-click -\> properties):

![image](../_static/audio/directing_audio_win10_4.png)
