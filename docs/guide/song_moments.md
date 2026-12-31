# Start a scene at a moment in a song

Start a scene at the drop, every time the song plays, without any page open. For this, LedFx needs
to know the title and artist of the song that's playing, how long it is, and how far into it you are.

**Just want lights that move to the music?** Then you don't need this. Any way that LedFx
can hear your music will do: see [Where is your music?](where_is_your_music.md)

## Where LedFx learns the song

The **Now playing** page shows what LedFx knows: open **Audio**, then **Use it on your lights**.
If it shows the song and the time within it, you can choose moments. [Now playing](../settings/now_playing.md)
explains what can tell LedFx this: Music Assistant, a Sendspin server, Spotify, or a player on the computer LedFx runs on.

A radio station doesn't say how long a song is, so its songs never start a scene.

## Choose a moment

1. Save the [scene](../settings/scenes.md) that you want.
2. Open the **Now playing** page, and play the song.
3. Under **Scenes in songs**, press **Start a scene here** at the right moment. LedFx saves that
   moment, so you can take your time choosing the scene.

You can choose a different scene for each moment, or remove it. Moments from LedFx 2 are
included too. The same list is on the Spotify integration's page.

- **Pressed too late?** Remove the moment, go back in the song and press again.
- **Skipped past a moment?** Its scene doesn't start. If you go back, it starts again.
- **Playing the song somewhere else?** Its scene starts there too, if LedFx knows what's playing:
  the same title and artist, and the length of the song. A live version or a remix counts as a
  different song, and starts nothing.
- **Don't want a scene to start any more?** Remove its moment. Switching off or removing the
  Spotify integration isn't enough, because something else can play the song.

LedFx stores the moments on your computer: the title, artist and length of the song, its Spotify ID
if the player provided it, the time, and the scene.

## With Spotify

LedFx learns what Spotify is playing through [Soloist](https://developer.spotify.com/personal/documentation/soloist),
Spotify's own speaker program. You need:

- A Spotify Premium account, to create the key for Soloist
- Soloist on the computer that runs LedFx. There is no version for Macs with an Intel processor.
- The music coming out of that computer. Through Soloist, LedFx follows only what plays there,
  not what you play on your phone or on another speaker.

1. In LedFx, open **Settings** and press **Add an integration**, then **Spotify**. The page walks
   you through getting Soloist and its key, and starting it.
2. In the Spotify app, open the list of devices and choose **LedFx**. The first time, the app has
   to be on the same network.
3. Back in LedFx, press **Add**.
4. If you also want the lights to move to the music, choose what this computer plays as the
   **Input** on the **Audio** page.

Soloist stops working 90 days after Spotify built it. When it does, download it again.
