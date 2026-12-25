# Sendspin Audio Streaming

[**Sendspin**](https://www.sendspin-audio.com/) is a synchronized multi-room audio system, integrated with [**Music Assistant**](https://www.music-assistant.io/) and [**Home Assistant**](https://www.home-assistant.io/).

LedFx can connect to a Sendspin server as a client to receive audio for real-time visualization — no local microphone or loopback device required.

:::: note
::: title
**WARNING**
:::
Sendspin support requires **Python 3.12 or later**.
If you are running an older Python version, Sendspin will not appear as an option.
Check `http://your-ledfx-ip:8888/api/info` — the `sendspin` feature flag should be `true`.
::::

:::: note
::: title
**VERSION COMPATIBILITY (MUSIC ASSISTANT)**
:::
LedFx 3.0.0 and newer need **Music Assistant 2.11 or newer**. LedFx may still
connect to Music Assistant 2.10, but the mute button of a group with LedFx can then
fail.

Other Sendspin servers need `aiosendspin` 11.0.0 or newer. The server in the
`sendspin` command line tool doesn't have it yet (version 9.1.0, December 2026).

If the server is so old that LedFx can't use it at all, LedFx says "This Sendspin
server is too old for LedFx" in its log and as the reason the audio input doesn't
work. Update Music Assistant, and LedFx connects by itself within about a minute. It
can say the same if something other than a Sendspin server answers at the address, so
check that if your Music Assistant is new enough.

Going back from LedFx 3 to LedFx 2? LedFx 2 can't read the Sendspin pairings that
LedFx 3 saved. It still plays without them, but can't save new pairings. To
start over, stop LedFx and delete `sendspin_pairings.json` from its config folder.
::::

## Overview

Instead of capturing audio from a local sound device, LedFx connects to a Sendspin server over the network via WebSocket. Audio is streamed in real-time and fed directly into LedFx's audio processing pipeline, enabling visualizations that are perfectly synchronized with the playback on other Sendspin clients.

**Key benefits:**

- No virtual audio cables, loopback devices, or OS-specific configuration needed
- Works across machines on the same network
- Audio stays in sync with other Sendspin rooms/clients
- Automatic server discovery via mDNS

## Requirements

- Python 3.12+
- A running [Sendspin server](https://www.sendspin-audio.com/) on your network
- Network connectivity between LedFx and the Sendspin server

## Sendspin-only mode

Set `LEDFX_SENDSPIN_ONLY=1` before starting LedFx to use only Sendspin
inputs. This skips PortAudio initialization, local audio device monitoring
and desktop media providers, and excludes browser audio inputs. If the saved
input is local or identified only by index, select a Sendspin server in the
audio settings before playback. Device indices can change in this mode.

The `sendspin` Docker target sets this flag and runs without PulseAudio.
Build it from the repository root:

```bash
docker build -f ledfx_docker/Dockerfile --target sendspin -t ledfx:sendspin .
docker run --rm -p 127.0.0.1:8888:8888 -v ledfx-config:/home/ledfx/ledfx-config ledfx:sendspin
```

Open `http://localhost:8888` on the Docker host. If discovery is unavailable
on the Docker bridge, add the server manually using its LAN address.

## Adding a Sendspin server

1. Open **Audio** and press **Add a sound server**.
2. Press **Search** under **Find Sendspin on your network**, and add yours. LedFx listens
   to it at once.

If it isn't found, choose **Sendspin** below that, and type:

- **Name**: what you call the server.
- **Address**: where it listens, such as `ws://music.local:8927/sendspin`. It begins with
  `ws://` or `wss://`. With `wss://`, LedFx's computer has to trust the server's
  certificate. If it doesn't, the Audio page says why.
- **LedFx's name there**, under **Advanced**: what the server calls this LedFx.

Then press **Add**. The server is in the list of **Input** on the **Audio** page
from then on, beside the other sources.

In Music Assistant, find the Sendspin player with the name you gave as **LedFx's name
there**. Enable the player there, then select it for playback or add it to a
playing group. Merely seeing the client connected or listed in a group does not
guarantee Music Assistant is sending it audio. When playback starts, LedFx logs
`Sendspin stream started` and begins receiving audio chunks.

LedFx has no volume and no mute in Music Assistant, because it plays no sound: the
volume and the mute of a group reach only the speakers, and the lights go on while the
speakers are muted. If you pause the music, the lights react as they do to silence.

To play to LedFx and speakers together, start the group from a speaker and add LedFx
to it. If LedFx leads the group, Music Assistant's page locks the volume and the mute
button of the group (seen in version 2.11.2).

LedFx keeps its place in a group when it restarts or connects again, if it is back
within three minutes. When you quit LedFx, choose another input or remove the server,
it leaves the group at once. If LedFx leads the group, the music then stops for
the whole group. Stopping LedFx's container or service looks like a restart: LedFx
leaves the group three minutes later.

When activated, LedFx will:

1. Connect to the Sendspin server via WebSocket
2. Ask for PCM Mono (about 0.8 Mbit/s), with FLAC Mono as a fallback
3. Begin receiving audio chunks with timing information
4. Feed the audio into the visualization pipeline synchronized with all other sendspin audio end points.
5. If the connection drops, LedFx will automatically attempt to reconnect with exponential backoff.

## Pairing and Security

LedFx currently enables Sendspin **unpaired access** when connecting. No pairing
token is needed for this path: LedFx does not offer a token or pairing-code UI.
If Music Assistant shows a `pairing_token` field, that is a request for a token
generated by the client, not a key to type literally. Return to the Sendspin
player in Music Assistant and enable it for unpaired playback instead.

The Sendspin connection is encrypted, but without pairing neither side has
cryptographic proof of the other's identity. An attacker with access to the
local network could impersonate a peer or intercept the connection. Use this
mode only on a network you trust. LedFx retains a persistent Sendspin identity
and pairing store for the protocol; unpaired access does not remove existing
pairing records or force a previously paired connection to become unpaired.

## Always-On Mode

Sendspin Always On is enabled by default. With this setting enabled, the Sendspin connection can stay active regardless of whether any effects are running.

This is a global setting found in the sendspin server management dialog (`sendspin_always_on`).

When enabled:

- The Sendspin audio stream starts immediately when a Sendspin device is selected, even without active effects.
- The stream remains active if all effects are removed.
- On boot, if a Sendspin device was previously selected and this setting is `true`, the stream starts automatically.

When disabled, Sendspin follows normal audio lifecycle behavior and may deactivate when no audio-reactive effects are subscribed.

This is useful for integrations where you want LedFx to be ready to visualize audio the moment playback begins, without requiring an effect to be pre-configured.


