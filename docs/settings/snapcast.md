# Snapcast

[Snapcast](https://github.com/snapcast/snapcast) plays the same music in several rooms at once. LedFx joins
your Snapserver as another client. It hears the music over your network, without a cable or a
microphone, and the lights keep time with the speakers.

## Add it

1. Open **Audio** and press **Add a sound server**, then **Snapcast**.
2. Type a name and the server's address, and press **Add**.

From then on, the server appears in the list under **Input** on the **Audio** page. On Snapcast's own page,
Snapweb, LedFx appears among the clients. Put it in the group whose music it should follow.

- The volume there doesn't affect the lights. If you mute LedFx there, they get no sound.
- If the server restarts, LedFx reconnects automatically.

**Stay connected to Snapcast**, under **Advanced** in the **Settings**, is on by default. LedFx then stays
among the clients even when no light needs sound. With it off, LedFx connects when a light needs sound.

(supported-codecs)=

## Which audio formats it can read

Snapserver sends **flac** unless you change it, and LedFx reads it at 16 or 24 bits. It also reads **pcm**,
at 16, 24 or 32 bits. It can't read **ogg** or **opus**: for those, set
[`codec`](https://github.com/snapcast/snapcast/blob/develop/doc/configuration.md) in `snapserver.conf` to `flac` or `pcm`, and
restart the server.

## When it doesn't work

| What you see | What to do |
|---|---|
| Snapweb doesn't list LedFx | On the **Audio** page, choose the server as **Input**. LedFx has to be able to reach the server's port 1704 |
| LedFx is listed, but the lights don't move | Is LedFx muted there, or in another group? Is a light running an effect that reacts to sound, such as **Energy**? |
| The lights are early or late | Change LedFx's latency in Snapweb, as for any other client |
| LedFx can't read the codec, or the size of the samples | See [Which audio formats it can read](#supported-codecs) |

A program can add servers too, with the [Snapcast Servers API](../apis/snapcast_servers.md).
