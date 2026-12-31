# Sendspin and Music Assistant

With [Sendspin](https://www.sendspin-audio.com/), LedFx joins your speakers as another player. It
hears the music over your network, without a cable or a microphone, and the lights keep time with
the speakers. [Music Assistant](https://www.music-assistant.io/) has Sendspin built in.

You need Music Assistant 2.11 or newer.

## Add it

1. Open **Audio** and press **Add a sound server**.
2. Press **Search** under **Find Sendspin on your network**, and add yours. LedFx starts listening
   to it right away.

If it isn't found, choose **Sendspin** below that, and type:

- **Name**: what you call the server.
- **Address**: where it listens, such as `ws://music.local:8927/sendspin`.
- **LedFx's name there**, under **Advanced**: what the server calls this LedFx.

Then press **Add**. From then on, the server appears in the list under **Input** on the **Audio** page.

## Play to it

In Music Assistant, LedFx is now among the players.

1. Start the music on one of your speakers.
2. Add LedFx to that speaker's group.

If Music Assistant shows **Pairing required** for LedFx, press **Start setup** and choose
**[Connect unpaired](https://www.music-assistant.io/player-support/sendspin/#setting-up-a-device)**.
LedFx doesn't have a pairing code. The connection is encrypted, but neither side can
verify who the other is, so only use it on a network you trust.

Good to know:

- LedFx doesn't play any sound, so it has no volume there. If you mute the speakers, the lights keep going.
- Start the music from a speaker, not from LedFx. If LedFx leads the group, Music Assistant locks
  the group's volume and mute button (seen in version 2.11.2), and the music stops for
  everyone when LedFx leaves.
- After a restart, LedFx rejoins its group, as long as the restart takes less than three minutes. If you
  quit LedFx or choose another input, it leaves the group.

**Stay connected to Sendspin**, under **Advanced** in the **Settings**, is on by default. LedFx then stays
among the players even when no light needs sound. With it off, LedFx connects when a light needs sound.

## When it doesn't work

| What you see | What to do |
|---|---|
| Music Assistant doesn't list LedFx | On the **Audio** page, choose the server as **Input**. It has to stay selected |
| LedFx is listed, but the lights don't move | Is LedFx in the group that's playing? Is a light running an effect that reacts to sound, such as **Energy**? |
| "This Sendspin server is too old for LedFx" | Update Music Assistant. LedFx then connects automatically. If it's new enough, check that the address is right |
| LedFx doesn't accept the certificate | With an address that starts with `wss://`, the computer LedFx runs on has to trust the server's certificate |
| The page doesn't offer Sendspin | You're running LedFx with a Python older than 3.12. Use a newer one |

Other Sendspin servers need `aiosendspin` 11 or newer. The `sendspin` command line
program, version 9.1.0, doesn't have it.

**Going back from LedFx 3 to LedFx 2?** LedFx 2 can't read the pairings that LedFx 3 saved, and can't
save new ones. It still plays music. To start over, quit LedFx and delete
`sendspin_pairings.json` in [its folder](../troubleshoot/trouble.md#where-ledfx-keeps-its-files).

(sendspin-only-mode)=

## A LedFx that only uses Sendspin

This is for a server or a container without sound. Set `LEDFX_SENDSPIN_ONLY=1` before you start
LedFx. It then doesn't look for a sound card, and only lists Sendspin servers under **Input**.

There is a Docker target for it, which you build in a copy of LedFx's repository:

```bash
docker build -f ledfx_docker/Dockerfile --target sendspin -t ledfx:sendspin .
docker run --rm -p 127.0.0.1:8888:8888 -v ledfx-config:/home/ledfx/ledfx-config ledfx:sendspin
```

Open `http://localhost:8888` on the same computer. If the search can't find the server from inside Docker, type its address.
