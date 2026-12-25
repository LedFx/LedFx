# Where is your music?

LedFx has to hear your music before the lights can move to it. The best way depends on where
the sound comes out, not on which app you play it with.

In short: **take the sound as early as you can.** From the computer that plays it is best,
then from a sound server, then through a cable. A microphone comes last, and works everywhere.

```mermaid
flowchart TD
    q0("Is there a computer that LedFx can run on?")
    q0 -- No --> a0["<b>WLED with its own microphone</b>"]
    q0 -- Yes --> q1("Does the sound come out of that computer?")
    q1 -- Yes --> a1["<b>What the computer plays</b><br>Nothing to buy"]
    q1 -- No --> q2("Is it wired to your speakers, so that it could?")
    q2 -- Yes --> a2["<b>Make it the speaker</b><br>Spotify: its app, or Soloist<br>Apple: shairport-sync"]
    q2 -- No --> q3("Do you use Music Assistant or Snapcast, or would you set one up?")
    q3 -- Yes --> a3["<b>Add it as a sound server</b><br>Best for several rooms"]
    q3 -- No --> q4("Does a speaker, TV, amplifier or mixer have a socket that sends sound out?")
    q4 -- Yes --> a4["<b>A cable</b><br>to the line in of LedFx’s computer"]
    q4 -- No --> a5["<b>A microphone</b><br>near a speaker"]
    classDef answer fill:#fde9c3,stroke:#b45309,color:#1c1917
    class a0,a1,a2,a3,a4,a5 answer
```

## The computer that LedFx runs on plays it

Music, films, games, a browser: LedFx hears all of it. Choose the input on the **Audio** page.

| Computer | What to choose |
|---|---|
| Windows | The output you listen on, with **[Loopback]** after its name. LedFx takes the usual one by itself |
| Mac, from macOS 14.2 | **System Audio [Loopback]**. macOS asks you to allow it |
| Older Mac | [BlackHole](../settings/directing_audio.md#macos), a free extra |
| Linux | The one with "monitor" in its name. If there is none, [**pulse**](../settings/directing_audio.md#linux) |

- **Bluetooth speakers or headphones** play later than LedFx hears. Raise **Delay of the
  lights** until they match.
- **Nothing arrives from a DJ program or a hi-fi player?** Some take the sound output for
  themselves, called ASIO or exclusive mode. Switch that off, or use a cable.

## That computer could be the speaker

This is for a small computer that is wired to your amplifier or speakers, such as a
Raspberry Pi, while you choose the music on your phone. The computer then shows up as a
speaker in your app, and LedFx hears what it plays.

- **Spotify:** its own app, if the computer has a screen. Without one,
  [Soloist](https://developer.spotify.com/personal/documentation/soloist), Spotify's
  own speaker program. See [below](#spotify-do-i-need-soloist).
- **iPhone, iPad or Mac:** [shairport-sync](https://github.com/mikebrady/shairport-sync), on
  Linux. Built for AirPlay 2, it plays in step with other AirPlay 2 speakers, so those can
  play in other rooms at the same time. For Docker, see [Installing](../installing.md#pulseaudio).

Then choose the input as for Linux above.

## Music Assistant or Snapcast plays it

LedFx joins as one more speaker that makes no sound of its own. It gets the music through your
network, together with the time to play it, so the lights keep step with the speakers. It needs
no sound card, so this is also the way for **Docker, a NAS or a server**.

- [Music Assistant](../settings/sendspin.md) (it calls this Sendspin). Put LedFx in the same group as
  your speakers, or it hears nothing.
- [Snapcast](../settings/snapcast.md)

Does Music Assistant play on speakers that LedFx can't join, and LedFx hears them with a microphone?
Then it can still [know the song](../settings/now_playing.md#music-assistant), for its cover's colors.

[Music Assistant](https://www.music-assistant.io/) is free. It needs a computer that stays on, and is
worth setting up if you want music and lights in several rooms.

| Your speakers | In step with LedFx, through Music Assistant? |
|---|---|
| Sendspin, AirPlay | Yes |
| Squeezebox | Most, but not the very first ones |
| Sonos | Yes, those that have AirPlay |
| Google Cast | [Experimental](https://www.music-assistant.io/player-support/google-cast/): it doesn't work with every speaker |
| Amazon Echo | Don't count on it. Use a cable or a microphone |

## Something else plays it

**A cable.** Look for a socket called line out, record out or headphones, on the amplifier, the TV,
the mixer or a speaker. Connect it to the line in of LedFx's computer. A Raspberry Pi and
many laptops have none: a small USB sound card adds it.

- **Speakers without a socket,** such as Sonos, Google Cast or Echo: some makes have a small box
  that joins the same group and has a line out, such as a Sonos Port or a WiiM streamer.
  Connect that to LedFx.
- **A TV:** check that its socket still works while its own speakers play.
- **A DJ:** use the mixer's record or booth output.

**A microphone.** Put it near a speaker. It needs nothing from the player, so it works with
Echo speakers, a Bluetooth speaker or a live band. It also hears people talk, and the beat is
harder to find.

**Only a phone and a Bluetooth speaker?** LedFx can't get the sound from the phone. Use a microphone,
or play the music on LedFx's computer and connect the speaker to that.

**No computer at all?** LedFx needs one. A [WLED](https://kno.wled.ge/) controller with a microphone
reacts to sound by itself.

## Spotify: do I need Soloist?

Mostly not. The lights react just as well without it.

| How you use Spotify | What to do |
|---|---|
| The app or the browser, on LedFx's computer | Nothing more: choose what the computer plays |
| On a phone, and LedFx's computer has the app open | Choose that computer from the devices in Spotify on your phone |
| On a phone, and LedFx's computer has speakers but no screen | **Soloist** |
| In several rooms, or on speakers in your network | Music Assistant. Its [Spotify Connect](https://www.music-assistant.io/plugins/spotify-connect/) shows a group of speakers as one device in Spotify. It brings Soloist itself, so don't install it again |
| On an Echo, a TV or a speaker that you want to keep using | A cable or a microphone |

Soloist needs a key, which takes a Premium account to make, and a new version at least every 90
days.

## Do you want the title and the cover too?

That is a separate question. [What plays](../settings/now_playing.md) can come from Music Assistant, or from
the players on LedFx's computer on Windows and Linux. A cable, a microphone and Snapcast bring
only the sound.

## Does LedFx hear it?

Start an effect that reacts to sound, such as **Energy**, on a light. Then play something and open
**Audio**. The bar under **What LedFx hears** moves with the music. If it doesn't, or if the lights are early or late, see [Sound and silence](../settings/directing_audio.md).
