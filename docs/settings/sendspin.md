# Sendspin and Music Assistant

With [Sendspin](https://www.sendspin-audio.com/), LedFx joins your speakers as one more player. It
hears the music through your network, without a cable or a microphone, and the lights keep time with
the speakers. [Music Assistant](https://www.music-assistant.io/) has Sendspin built in.

You need Music Assistant 2.11 or newer.

## Add it

1. Open **Audio** and press **Add a sound server**.
2. Press **Search** under **Find Sendspin on your network**, and add yours. LedFx listens
   to it at once.

If it isn't found, choose **Sendspin** below that, and type:

- **Name**: what you call the server.
- **Address**: where it listens, such as `ws://music.local:8927/sendspin`.
- **LedFx's name there**, under **Advanced**: what the server calls this LedFx.

Then press **Add**. From then on, the server is in the list under **Input** on the **Audio** page.

## Play to it

In Music Assistant, LedFx is now among the players.

1. Start the music on one of your speakers.
2. Add LedFx to that speaker's group.

If Music Assistant shows **Pairing required** for LedFx, press **Start setup** and choose
**[Connect unpaired](https://www.music-assistant.io/player-support/sendspin/#setting-up-a-device)**.
LedFx has no pairing code. The connection is encrypted, but neither side can
check who the other is. So use it only in a network you trust.

Good to know:

- LedFx makes no sound, so it has no volume there. If you mute the speakers, the lights go on.
- Start from a speaker, not from LedFx. If LedFx leads the group, Music Assistant locks
  the volume and the mute button of the group (seen in version 2.11.2), and the music stops for
  all when LedFx leaves.
- After a restart, LedFx is back in its group, if that takes less than three minutes. If you
  quit LedFx or choose another input, it leaves the group.

**Stay connected to Sendspin**, in the **Settings** under **Advanced**, is on from the start. LedFx then stays
among the players while no light needs sound. Without it, LedFx connects when a light does.

## When it doesn't work

| What you see | What to do |
|---|---|
| Music Assistant doesn't list LedFx | On the **Audio** page, choose the server as **Input**. It has to stay chosen |
| LedFx is listed, but the lights don't move | Is LedFx in the group that plays? Does a light run an effect that reacts to sound, such as **Energy**? |
| "This Sendspin server is too old for LedFx" | Update Music Assistant. LedFx then connects by itself. If it is new enough, look whether the address is right |
| LedFx doesn't accept the certificate | With an address that starts with `wss://`, LedFx's computer has to trust the certificate of the server |
| The page doesn't offer Sendspin | You run LedFx with a Python older than 3.12. Use a newer one |

Other Sendspin servers need `aiosendspin` 11 or newer. The `sendspin` command line
program, version 9.1.0, doesn't have it.

**Back from LedFx 3 to LedFx 2?** LedFx 2 can't read the pairings that LedFx 3 saved, and can't
save new ones. It still plays. To start over, quit LedFx and delete
`sendspin_pairings.json` in [its folder](../troubleshoot/trouble.md#where-ledfx-keeps-its-files).

(sendspin-only-mode)=

## A LedFx that only uses Sendspin

This is for a server or a container without sound. Set `LEDFX_SENDSPIN_ONLY=1` before you start
LedFx. It then looks for no sound card, and lists only Sendspin servers as **Input**.

There is a Docker target for it, which you build in a copy of LedFx's repository:

```bash
docker build -f ledfx_docker/Dockerfile --target sendspin -t ledfx:sendspin .
docker run --rm -p 127.0.0.1:8888:8888 -v ledfx-config:/home/ledfx/ledfx-config ledfx:sendspin
```

Open `http://localhost:8888` on the same computer. If the search finds no server from inside Docker, type its address.
