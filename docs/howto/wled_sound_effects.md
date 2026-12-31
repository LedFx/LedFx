# Let WLED's own sound effects follow LedFx

WLED has its own sound effects: the ones with ♪ or ♫ next to their name. They need a
microphone, or another device that tells them what it hears. LedFx can be that device.
All your WLEDs then follow the same music, even those without a microphone, including an
ESP8266, which can't use one.

This is a different way to light a WLED from adding it to LedFx as a device. As a device, LedFx draws
the effect and sends the color of every LED. Here WLED draws, and LedFx only tells it how
loud the music is and which tones are in it. That's very little data, so it suits weak
Wi-Fi and very long strips.

## What you need

- On an ESP32, ESP32-S2 or ESP32-S3: WLED 0.15 or newer.
- On an ESP8266 or an ESP32-C3: WLED 16 or newer.
- WLED's standard builds. The builds for 1 MB of memory (ESP01) and `ESP02_min` don't have
  sound effects that can follow another device.

## Step 1: Switch it on in LedFx

Open **Devices** and press your WLED. Under **Sound for WLED**, press **Set this up**, and then **Add**. LedFx
then opens the **Sound for WLED** page, which you can also find under **Settings**. Its settings:

- **Send to**: all WLEDs on the network, or the ones that you choose. Each chosen WLED gets
  its own packets, which arrive more reliably over Wi-Fi. At first, the WLEDs that are
  devices in LedFx are chosen. If you add another WLED to LedFx later, choose it here too. LedFx follows a WLED when
  its address changes.
- **Port**, under **Advanced**: the same as on the WLEDs.

While it's on, LedFx listens to the sound input, as it does for an effect. You don't need a light
or an effect in LedFx for it.

## Step 2: Set each WLED to receive

If you choose the WLEDs, LedFx asks each one whether it can follow the sound, and tells you what
it still needs. If it only needs a restart, press **Restart it**. Otherwise press **Set it up**, and LedFx changes
only these settings:

- **AudioReactive** is switched on,
- its **sync mode** is set to **Receive**,
- its **sync port** is set to the port in LedFx.

Then it restarts the WLED. That often takes about 20 seconds, but some need a few minutes to reconnect
to their Wi-Fi. LedFx waits up to 10 minutes. The WLED then shows what it normally shows when
it's switched on: any effect or color that you didn't save on it is lost. LedFx never does this automatically, and
afterwards it checks that all the WLED's other settings are unchanged.

LedFx can set up WLED 0.14, 0.15, 16.0 and 16.1. It changes nothing, and tells you so before you press anything, for

- another version of WLED,
- a WLED that is locked with a PIN: enter the PIN in the WLED's settings first, and try again,
- a WLED with a usermod that has a setting WLED's own page can't save as it is.

You can also do it yourself in WLED:

1. Open **Config**, then **Usermods**, and find **AudioReactive**.
2. Tick **Enabled**.
3. Under **Sync**, set the **port** to the one in LedFx (`11988` unless you changed it) and the
   **mode** to **Receive**.
4. Save, and restart the WLED. It only uses a new port after a restart.

## Step 3: Choose an effect

You can choose it in two places:

- **In LedFx**, if you chose the WLEDs there: press **Choose its effect** next to a WLED that is
  ready. The list shows the effects that follow the sound, and with **All**, the others too. If
  the WLED has several segments, choose the **Segment** first. An effect comes with its own
  speed and settings, as in WLED, and some come with a palette. Your earlier settings for that segment
  are lost, but its colors stay. A playlist running on the WLED stops. LedFx doesn't
  save the effect on the WLED: after a restart, the WLED shows whatever it's set to show at startup.
- **In WLED itself**: choose one with ♪ or ♫ next to its name.

If LedFx also lights the same WLED, the WLED shows what LedFx draws. Its own effect only shows once all
the lights in LedFx that use it are off.

## Only one device may send on a port

If two devices send on the same port, the lights jump between them. The second one might be another
LedFx, or a WLED with a microphone whose mode is **Send**. LedFx says so on the integration's
page when it hears another sender. It can't hear one that only sends to chosen WLEDs.

- Set the WLED that sends to **Receive** as well, or
- give each sender its own port, and set each WLED to the port of the sender that it should
  follow. For two groups of WLEDs with different settings, add the integration twice.

## When LedFx sends

LedFx sends up to 40 small packets a second while it can hear sound. A second after the sound stops,
it tells the WLEDs that it's silent, and then sends nothing until there's sound again.
It does the same when you pause LedFx, or switch off the integration.

## When the lights don't follow

- Check **Info** in WLED. **Audio Source** says *UDP sound sync - receiving* while packets
  are arriving, and *idle* when they aren't.
- Can LedFx hear the sound? See [Choose what LedFx listens to](../settings/audio.md).
- Is the port the same in LedFx and on the WLED, and has the WLED been restarted since?
- Some routers and Wi-Fi access points block traffic that goes to all devices (multicast). In that case,
  choose the WLEDs in LedFx.
- In Docker, LedFx can only reach all WLEDs at once if it uses the computer's network
  (`network_mode: host`). With chosen WLEDs, it works without that.
