# Now playing

When LedFx knows which track is playing, your lights can take on the colors of its cover, show
the cover, or scroll the artist and title across.

Open **Audio** and press **Use it on your lights**.

## Who says what plays

- A [Sendspin](sendspin.md) server, such as Music Assistant, reports it automatically.
- **Spotify**, once you've added it under Integrations, reports it through Soloist, Spotify's own
  speaker program, on the computer LedFx runs on. LedFx only searches for a song's cover while **Players
  on LedFx's computer** is on, because the search tells MusicBrainz what's playing. The cover stays until
  the next song.
- **Music Assistant**, once you've added it under Integrations, reports what's playing on any of its
  speakers: see [below](#music-assistant).
- **Players on LedFx's computer** reads what the media players on that computer are playing, on Windows and
  Linux. It's off until you switch it on, because LedFx then sends the artist and title to
  MusicBrainz to find the cover: see [Privacy](../privacy.md). Switching it off again
  deletes the cover that LedFx saved.

If several are playing at the same time, a Sendspin server comes first, then Spotify, then Music
Assistant, then the players on LedFx's computer. One that has been paused for more than a few
seconds gives way to one that's playing.

## Music Assistant

If your music plays *through* LedFx, as one of Music Assistant's
[Sendspin](sendspin.md) speakers, you don't need anything else. Add the integration when the music
plays on other speakers and LedFx hears it through a microphone, for example. You need Music
Assistant 2.7 or newer.

1. In Music Assistant, open **Settings**, **Profile**, **Security**, and create a long-lived access token there. It's
   only shown once, and lasts a year: LedFx then tells you that it needs a new one.
2. In LedFx, open **Settings**, press **Add an integration**, then **Music Assistant**. Press
   **Search**, then **Use** next to the server it finds. If it doesn't find one, enter the
   address you use to open Music Assistant, without `http://` and the port.
3. Paste the token, and press **Add**.

LedFx takes the song and the cover from the first speaker that starts playing, and sticks with
it until it stops, or until it's paused for more than a few seconds while another one plays. If
several people in your home listen to music, choose the speaker on the integration's page, under
**Which speaker to follow**. Speakers that play as
a group count as one. A speaker that Music Assistant hides, such as a browser's player,
doesn't count.

LedFx only sends the token to that address. If you change the address, it asks for the
token again.

## What your lights can do

| Switch | What happens when a track starts |
|---|---|
| **Colors from the cover** | Effects with a gradient take on the cover's colors, including the cover that's showing when you switch it on |
| **Artist and title** | They scroll across the light, which then carries on with what it was doing |
| **The cover** | The light shows it, and then carries on with what it was doing |

Under **Scenes in songs**, you choose the [moments in a song](../guide/song_moments.md) when a
scene starts. For the three switches, you choose the lights. Artist and title, and the cover, look best on a matrix.

A single effect can behave differently from the others: **When a track with a cover plays**,
under **Advanced** in its settings, can keep its own gradient or always use the cover's.

## When the cover is missing or wrong

LedFx uses the cover that the player or the server provides. If a player on the computer LedFx runs on
doesn't provide one, LedFx searches by artist and title. That takes a few seconds, or half a minute
or more when the search service is busy, and may find a different album by the same artist.
If it doesn't find one, the last song's cover is removed, and the lights keep their colors.
