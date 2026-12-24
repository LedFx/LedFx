# Scenes at a moment in a song

Start a scene at the drop, every time the song plays, with no page open. LedFx knows the
song and the place in it through [Soloist](https://developer.spotify.com/personal/documentation/soloist),
Spotify's own speaker program.

**Do you only want lights that move to the music?** Then you don't need this. Any way that LedFx
hears your music will do: see [Where is your music?](where_is_your_music.md)

## Before you start

- A Spotify account with Premium, to make the key for Soloist
- Soloist on the computer that runs LedFx. There is none for Macs with an Intel processor.
- The music comes out of that computer. LedFx doesn't follow what you play on your phone or on
  another speaker.

## Connect it

1. In LedFx, open **Settings** and press **Add an integration**, then **Spotify**. The page leads
   you through getting Soloist, its key and starting it.
2. In the Spotify app, open the list of devices and choose **LedFx**. The first time, the app has
   to be in the same network.
3. Back in LedFx, press **Connect**.
4. For lights that also move to the music, choose what this computer plays as **Input** on the
   **Audio** page.

Soloist stops working 90 days after Spotify made it. Then download it again.

## Choose a moment

1. Save the [scene](../settings/scenes.md) that you want.
2. Open **Settings**, then **Spotify**, and play the song.
3. Press **Start a scene here** at the right moment. LedFx keeps that moment, so take your time to
   choose the scene.

The moments are listed under **Scenes in songs**. You can choose another scene for each, or
remove it. Moments from the classic page are there too.

- **You pressed too late?** Remove it, go back in the song and press again.
- **You jump over a moment?** Its scene doesn't start. When you go back, it starts again.

LedFx keeps the moments on your computer: the song's name and its id at Spotify, the time, and the
scene. Removing Spotify from LedFx deletes them.
