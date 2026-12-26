# Try LedFx without lights

On a new LedFx, press **Try it on the screen** on the **Lights** page. You get a strip that is
only on your screen, with an effect that runs. The page says whether LedFx hears your music.
Once you have LEDs, press **Add a device** there, and **Remove** when you don't need the
one on the screen any more.

## A matrix, or more of them

A *dummy* is a device that isn't there, for as many lights on the screen as you want. With one
you can try a matrix before you buy it.

1. Open **Devices** and press **Add a device**, then **Dummy**.
2. Give it a name and a **Number of LEDs**: 60 for a strip, or 1024 for a matrix of 32 by
   32.
3. Press **Add**. Its light opens.

For a matrix, press **Light settings**, then **Place them on a picture**. Type how many
LEDs there are **Across** and **Down**, and press **Save**. Then choose an effect from
**Matrix**.

![A matrix that shows Plasma2d](../_static/guide/light.jpg)

**Equalizer2d** shows how loud each part of the sound is, from low to high. That makes it
good for a look at [what LedFx hears](../settings/directing_audio.md).

## On the whole screen, or in OBS

Press the corners on the picture of a light, or double-click the picture, and it fills the
screen. **Esc** ends that. On an iPhone it fills the window.

[OBS](https://obsproject.com/) can show the same, such as behind a stream:

1. On the page of the light, press **⋯** and then **Copy the link to its picture**.
2. In OBS, add a **Browser** source and paste the link as its **URL**.
3. Set its **Width** to 1920 and its **Height** to 1080, or to the size of your canvas.

The source has only the pixels, on black. The link stays the same when you rename the light,
and the picture comes back by itself after LedFx was restarted. Start LedFx before OBS: if the
source stays empty, open its properties and press **Refresh cache of current page**.

If OBS runs on another computer, open LedFx by the address of its computer before you copy
the link, not by `localhost`. With LedFx in Home Assistant, open LedFx's own address with its
port.

A matrix with the shape of the screen fills all of it, such as 128 across and 72 down.

## A whole house

Many dummies with scenes and playlists come in one file: see
[Load the example](example_config.md).
