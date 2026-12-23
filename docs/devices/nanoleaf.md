# Nanoleaf Device

**Nanoleaf** LED panels are consumer modular systems that can be arranged in creative configurations.

Nanoleaf lib support has improved, and seen to be mostly stable on UDP at 30 FPS. TCP is the fallback protocol but limited to ~5 FPS.

Nanoleaf release new hardware and firmware which may be incompatible. If you have an issue with a Nanoleaf device then reach out on discord.

## Supported Models

Nanoleaf original integration was against Shape Triangles. Other device may work.

Please appreciate LedFx Dev don't have access to the Nanoleaf variants, so if you want support you will likely need to be willing to test.

## Setup

1. In LedFx, open **Devices**. The Nanoleaf is under **Found on your network**, with the
   name printed on it, such as "Canvas ADF9". Press **Set up** beside it.
2. Hold the power button of the Nanoleaf for 5 to 7 seconds, until its lights flash. You
   have a minute. For a Skylight, choose **Connect to API** in the settings of the device in
   the Nanoleaf app instead.
3. LedFx adds it and makes a light for it, which opens next.

It isn't in the list? Then press **Add a device** and choose **Nanoleaf**. Type a name and
the **IP address**, which your router shows. Leave the ports as they are, and **Auth token**
empty. Press **Add device**: LedFx says what to press on the Nanoleaf. Do that, and press
**Add device** again within 30 seconds.

LedFx can't use Nanoleaf lights that have only Bluetooth or Thread.

After a reset of the Nanoleaf you need a new token. Open the device under **Devices**,
remove the stored **Auth token** and press **Save**. Hold the power button as in step 2, and
within 30 seconds press **Restart LedFx** in the settings.

If the panels show nothing, set **How LedFx sends to nanoleaf** to TCP. That is limited to
about 5 frames a second.

## Pixel count and layout

LedFx will automatically read pixel count and layout from the Nanoleaf controller and map these to a 1d strip.