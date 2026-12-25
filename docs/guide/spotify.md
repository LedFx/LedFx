# Scenes at a moment in a song

Start a scene at the drop, every time the song plays, with no page open. For this, LedFx has to
know the title and the artist of the song that plays, how long it is, and the place in it.

**Do you only want lights that move to the music?** Then you don't need this. Any way that LedFx
hears your music will do: see [Where is your music?](where_is_your_music.md)

## Who tells LedFx

The page **What plays** shows what LedFx knows: open **Audio**, then **Show it on your lights**.
If the song and the time in it are there, you can choose moments. [What plays](../settings/now_playing.md)
says who can tell it: Music Assistant, a Sendspin server, Spotify, or a player on LedFx's computer.

A radio station doesn't tell how long a song is, so its songs start nothing.

## Choose a moment

1. Save the [scene](../settings/scenes.md) that you want.
2. Open the page **What plays**, and play the song.
3. Under **Scenes in songs**, press **Start a scene here** at the right moment. LedFx keeps that
   moment, so take your time to choose the scene.

You can choose another scene for each moment, or remove it. Moments from the classic page are
there too. The same list is on the page of the Spotify integration.

- **You pressed too late?** Remove it, go back in the song and press again.
- **You jump over a moment?** Its scene doesn't start. When you go back, it starts again.
- **You play the song somewhere else?** Its scene starts there too, if LedFx knows what plays:
  the same title and artist, and how long the song is. A live version or a remix is another
  song, and starts nothing.
- **You no longer want a scene to start?** Remove its moment. To switch the Spotify integration
  off or to remove it is not enough: something else can play the song.

LedFx keeps the moments on your computer: the title, the artist and the length of the song, its id
at Spotify if the player told it, the time, and the scene.

## With Spotify

LedFx knows what Spotify plays through [Soloist](https://developer.spotify.com/personal/documentation/soloist),
Spotify's own speaker program. You need:

- A Spotify account with Premium, to make the key for Soloist
- Soloist on the computer that runs LedFx. There is none for Macs with an Intel processor.
- The music comes out of that computer. Through Soloist, LedFx follows only what plays there,
  not what you play on your phone or on another speaker.

1. In LedFx, open **Settings** and press **Add an integration**, then **Spotify**. The page leads
   you through getting Soloist, its key and starting it.
2. In the Spotify app, open the list of devices and choose **LedFx**. The first time, the app has
   to be in the same network.
3. Back in LedFx, press **Add**.
4. For lights that also move to the music, choose what this computer plays as **Input** on the
   **Audio** page.

Soloist stops working 90 days after Spotify made it. Then download it again.
