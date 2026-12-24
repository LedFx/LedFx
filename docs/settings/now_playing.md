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
- **Players on LedFx's computer** reads what the media players there play, on Windows and
  Linux. It is off until you switch it on, because LedFx then sends artist and title to
  MusicBrainz to find the cover: see [Privacy](../privacy.md). Switching it off again
  deletes the cover that LedFx kept.

If several play at the same time, a Sendspin server comes first, then Spotify, then the
players on LedFx's computer. One that is paused for more than a few seconds makes room for
one that plays.

## What your lights can do

| Switch | What happens when a track starts |
|---|---|
| **Colors from the cover** | Effects with a gradient take the colors of the cover |
| **Artist and title** | They run across the light, which then goes on with what it did |
| **The cover** | The light shows it, and then goes on with what it did |

For each you choose the lights. Artist and title, and the cover, look best on a matrix.

One effect can do it differently from the others: **When a track with a cover plays**,
under **Advanced** in its settings, can keep its own gradient or always take the cover's.

## When the cover is missing or wrong

LedFx takes the cover that the player or the server gives. If a player on LedFx's computer
gives none, LedFx searches with artist and title, which takes some seconds and can find
another album of the same artist. If it finds none, the last song's cover goes, and the
lights keep their colors.
