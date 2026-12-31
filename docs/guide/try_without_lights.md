# Try LedFx without lights

In a new LedFx, press **Try it on the screen** on the **Lights** page. You get a strip that
only exists on your screen, with an effect running. The page tells you whether LedFx can hear your music.
Once you have LEDs, press **Add a device** there, and **Remove** when you no longer need the
one on the screen.

## A matrix, or more of them

A *dummy* is a device that doesn't really exist, so you can have as many lights on the screen as you want.
With one, you can try out a matrix before you buy it.

1. Open **Devices** and press **Add a device**, then **Dummy**.
2. Give it a name and a **Number of LEDs**: 60 for a strip, or 1024 for a 32 by 32
   matrix.
3. Press **Add**. Its light opens.

For a matrix, press **Place them on a picture** on that page. Type how many LEDs there are
**Across** and **Down**, and press **Save**. Then choose an effect from **Matrix**.

![A matrix that shows Plasma2d](../_static/guide/light.jpg)

**Equalizer2d** shows how loud each part of the sound is, from low to high. That makes it
a good way to see [what LedFx hears](../settings/audio.md).

## On the whole screen, or in OBS

Press the corners on a light's picture, or double-click the picture, to make it fill the
screen. Press **Esc** to go back. On an iPhone, it fills the window.

[OBS](https://obsproject.com/) can show it too, for example behind a stream:

1. On the light's page, press **⋯** and then **Copy the link to its picture**.
2. In OBS, add a **Browser** source and paste the link as its **URL**.
3. Set its **Width** to 1920 and its **Height** to 1080, or to the size of your canvas.

Each device has a link like this too: open **Devices**, choose the device and press **⋯**. A light's
link always shows that light, while a device's link shows whatever is on its LEDs, no matter which
light is on. So if you have a dummy for each wall of a stage, use the links of the devices: each
wall then shows its own light, or its part of a light that covers all the walls.

The source shows only the pixels, on black. The link stays the same if you rename the light or the
device, and the picture comes back automatically after LedFx restarts. Start LedFx before OBS: if the
source stays empty, open its properties and press **Refresh cache of current page**.

If OBS is running on another computer, open LedFx at the address of the computer it runs on, not at
`localhost`, before you copy the link. With LedFx in Home Assistant, open LedFx's own address and
port.

A matrix with the same shape as the screen fills all of it, such as 128 across and 72 down.

## A whole house

You can get many dummies, with scenes and playlists, in one file: see
[Try the example setup](../howto/example_setup.md).
