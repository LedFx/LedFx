# Snapcast

[Snapcast](https://github.com/snapcast/snapcast) plays the same music in several rooms at once. LedFx joins
your Snapserver as one more client. It hears the music through your network, without a cable or a
microphone, and the lights keep time with the speakers.

## Add it

1. Open **Audio** and press **Add a sound server**, then **Snapcast**.
2. Type a name and the address of the server, and press **Add**.

From then on, the server is in the list under **Input** on the **Audio** page. In Snapcast's own page,
Snapweb, LedFx is among the clients. Put it in the group whose music it should follow.

- The volume there changes nothing for the lights. If you mute LedFx there, they get no sound.
- If the server restarts, LedFx connects again by itself.

**Stay connected to Snapcast**, in the **Settings** under **Advanced**, is on from the start. LedFx then stays
among the clients while no light needs sound. Without it, LedFx connects when a light does.

(supported-codecs)=

## Which sound it can read

Snapserver sends **flac** unless you change it, and LedFx reads that with 16 or 24 bits. It also reads **pcm**,
with 16, 24 or 32 bits. It can't read **ogg** and **opus**. Then set
[`codec`](https://github.com/snapcast/snapcast/blob/develop/doc/configuration.md) in `snapserver.conf` to `flac` or `pcm`, and
restart the server.

## When it doesn't work

| What you see | What to do |
|---|---|
| Snapweb doesn't list LedFx | On the **Audio** page, choose the server as **Input**. LedFx has to reach its port 1704 |
| LedFx is listed, but the lights don't move | Is LedFx muted there, or in another group? Does a light run an effect that reacts to sound, such as **Energy**? |
| The lights are early or late | Change the latency of LedFx in Snapweb, as for any other client |
| LedFx can't read the codec, or the size of the samples | See [Which sound it can read](#supported-codecs) |

A program can add servers too, with the [Snapcast Servers API](../apis/snapcast_servers.md).
