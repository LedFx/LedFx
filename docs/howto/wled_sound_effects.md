# How to: Let WLED's own sound effects follow LedFx

WLED has sound effects of its own: those with ♪ or ♫ beside their name. They need a
microphone, or another device that tells them what it hears. LedFx can be that device.
All your WLEDs then follow the same music, also those without a microphone, and also an
ESP8266, which can't use one.

This is another way to light a WLED than adding it to LedFx as a device. There LedFx draws
the effect and sends the color of every LED. Here WLED draws, and LedFx only tells it how
loud the music is and which tones are in it. That is little to send, so it suits a weak
Wi-Fi and very long strips.

## What you need

- On an ESP32, ESP32-S2 or ESP32-S3: WLED 0.15 or newer.
- On an ESP8266 or an ESP32-C3: WLED 16 or newer.
- WLED's standard builds. Those for 1 MB of memory (ESP01), and `ESP02_min`, have no sound
  effects that can follow another device.

## Step 1: Switch it on in LedFx

Go to **Settings**, add the integration **Sound for WLED**, and switch it on. Its settings:

- **Send to**: all WLEDs in the network, or the ones that you choose. Each chosen WLED gets
  its own packets, which arrive better over Wi-Fi. You can only choose WLEDs that LedFx has as
  devices: add one that it has found first. LedFx follows a WLED that gets another address.
- **Port**, under **Advanced**: the same as in the WLEDs.

While it is on, LedFx listens to the sound input, as it does for an effect. You need no light
and no effect in LedFx for it.

## Step 2: Set each WLED to receive

If you choose the WLEDs, LedFx asks each of them whether it can follow the sound, and says what
it still needs. Let LedFx **set it up**, and it changes only that:

- **AudioReactive** is switched on,
- its **sync mode** is set to **Receive**,
- its **sync port** is set to the port in LedFx.

Then it restarts the WLED. That often takes about 20 seconds, but some need a few minutes to get back
into their Wi-Fi. LedFx waits up to 10 minutes for it. The WLED then shows what it shows after
being switched on: an effect or a color that you didn't save in it is gone. LedFx never does this by itself, and it
checks afterwards that all other settings of the WLED are as they were.

LedFx sets up WLED 0.14, 0.15, 16.0 and 16.1. It changes nothing, and says so before you press, in

- another version of WLED,
- a WLED that is locked with a PIN: enter the PIN in the WLED's settings first, and try again,
- a WLED with a usermod that has a setting WLED's own page can't save as it is.

You can also do it yourself, in WLED:

1. Open **Config**, then **Usermods**, and find **AudioReactive**.
2. Tick **Enabled**.
3. Under **Sync**, set the **port** to the one in LedFx (`11988` unless you changed it) and the
   **mode** to **Receive**.
4. Save, and restart the WLED. It only takes a new port after a restart.

## Step 3: Choose an effect

Choose it in one of two places:

- **In LedFx**, if you choose the WLEDs there: press **Choose its effect** at a WLED that is
  ready. The list has the effects that follow the sound, and with **All** the others too. If
  the WLED has several segments, choose the **Segment** first. An effect comes with its own
  speed and settings, as in WLED, and some with a palette. What you had set for that segment
  before is gone, but its colors stay. A playlist that runs in the WLED ends. LedFx doesn't
  save the effect in the WLED: after a restart it shows what it is set to show then.
- **In WLED itself**: choose one with ♪ or ♫ beside its name.

Does LedFx light the same WLED? Then it shows what LedFx draws. Its own effect shows once all
lights in LedFx that use it are off.

## Only one device may send on a port

With two that send on the same port, the lights jump between them. The second can be another
LedFx, or a WLED with a microphone whose mode is **Send**. LedFx says so on the integration's
page when it hears another one. It can't hear one that sends to chosen WLEDs only.

- Set the WLED that sends to **Receive** as well, or
- give each sender a port of its own, and set each WLED to the port of the one that it should
  follow. For two groups of WLEDs with different settings, add the integration twice.

## When LedFx sends

LedFx sends up to 40 small packets a second while it hears sound. A second after the sound has
ended it tells the WLEDs that it is silent, and then sends nothing until there is sound again.
It does the same when you pause LedFx, or switch the integration off.

## When the lights don't follow

- Look at **Info** in WLED. **Audio Source** says *UDP sound sync - receiving* while packets
  arrive, and *idle* when none do.
- Does LedFx hear the sound? See [Directing Audio](../settings/directing_audio.md).
- Is the port the same in LedFx and in the WLED, and was the WLED restarted since?
- Some routers and Wi-Fi access points hold back what goes to all devices (multicast). Choose
  the WLEDs in LedFx then.
- In Docker, LedFx reaches all WLEDs at once only with the network of the computer
  (`network_mode: host`). With chosen WLEDs it works without that.

## For developers

LedFx sends version 2 of WLED's audio sync packet, to the multicast group `239.0.0.1` or to
each chosen WLED. The bands come from the melbank that reaches highest, in the 16 ranges that WLED
uses. See `ledfx/wled_sound.py`.

LedFx sets up a WLED with what the **Save** button of WLED's own usermods page sends
(`POST /settings/um`), and with every setting on that page as it was. It writes nothing to
`/json/cfg`: WLED sets much of what such a write leaves out anew, such as its gamma correction, its
white and its remotes, and can lose its I2C pins. See `ledfx/wled_audio_reactive.py` before you add a
version of WLED there, and `ledfx/wled_effects.py`, which chooses one of WLED's own effects.
