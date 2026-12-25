# What plays

When LedFx knows which track plays, your lights can take the colors of its cover, show
the cover, or run artist and title across.

Open **Audio** and press **Show it on your lights**.

## Who says what plays

- A [Sendspin](sendspin.md) server, such as Music Assistant, says it by itself.
- **Spotify**, once you added it under Integrations, says it through Soloist, Spotify's own
  speaker program, on LedFx's computer. LedFx searches for a song's cover only while **Players
  on LedFx's computer** is on, because that tells MusicBrainz what plays. The cover stays until
  the next song.
- **Music Assistant**, once you added it under Integrations, says what plays on any of its
  speakers: see [below](#music-assistant).
- **Players on LedFx's computer** reads what the media players there play, on Windows and
  Linux. It is off until you switch it on, because LedFx then sends artist and title to
  MusicBrainz to find the cover: see [Privacy](../privacy.md). Switching it off again
  deletes the cover that LedFx kept.

If several play at the same time, a Sendspin server comes first, then Spotify, then Music
Assistant, then the players on LedFx's computer. One that is paused for more than a few
seconds makes room for one that plays.

## Music Assistant

If your music plays *through* LedFx, as one of Music Assistant's
[Sendspin](sendspin.md) speakers, you need nothing more. Add the integration when the music
plays on other speakers, and LedFx hears it with a microphone, for example. You need Music
Assistant 2.7 or newer.

1. In Music Assistant, open **Settings**, **Profile**, **Security**, and make a long-lived access token there. It is
   shown only once, and is good for a year: LedFx then says that it needs a new one.
2. In LedFx, open **Settings**, press **Add an integration**, then **Music Assistant**. Press
   **Search**, and **Use** beside the server that it finds. If it finds none, enter the
   address that you open Music Assistant with, without `http://` and the port.
3. Paste the token, and press **Add**.

LedFx takes the song and the cover from the first speaker that plays, and stays with that
one until it stops, or is paused for more than a few seconds while another one plays. If
several people listen in your home, choose the speaker that counts on the integration's
page, under **Whose song counts**. Speakers that play as
a group count as one. One that Music Assistant hides, such as the player of a browser,
doesn't count.

LedFx gives the token to that address only. If you change the address, it asks for the
token again.

## What your lights can do

| Switch | What happens when a track starts |
|---|---|
| **Colors from the cover** | Effects with a gradient take the colors of the cover, also of the one that shows when you switch it on |
| **Artist and title** | They run across the light, which then goes on with what it did |
| **The cover** | The light shows it, and then goes on with what it did |

Under **Scenes in songs** you choose the [moments in a song](../guide/spotify.md) at which a
scene starts. For the three switches you choose the lights. Artist and title, and the cover, look best on a matrix.

One effect can do it differently from the others: **When a track with a cover plays**,
under **Advanced** in its settings, can keep its own gradient or always take the cover's.

## When the cover is missing or wrong

LedFx takes the cover that the player or the server gives. If a player on LedFx's computer
gives none, LedFx searches with artist and title. That takes some seconds, or half a minute
and more when the search service is busy, and can find another album of the same artist.
If it finds none, the last song's cover goes, and the lights keep their colors.
