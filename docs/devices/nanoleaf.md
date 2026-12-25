# Nanoleaf

LedFx lights Nanoleaf panels, and other Nanoleaf lights with Wi-Fi, over your network. It can't use those
that have only Bluetooth or Thread.

We haven't tried every model. If yours doesn't work, tell us on [Discord](https://discord.gg/xyyHEquZKQ).

## Setup

1. In LedFx, open **Devices** and press **Add a device**. The Nanoleaf is under **Found on your
   network**, with the name printed on it, such as "Canvas ADF9". Press **Set up** beside it.
2. Hold the power button of the Nanoleaf for 5 to 7 seconds, until its lights flash. You
   have a minute. For a Skylight, choose **Connect to API** in the settings of the device in
   the Nanoleaf app instead.
3. LedFx adds it and makes a light for it, which opens next.

It isn't in the list? Then choose **Nanoleaf** under **Choose a type**. Type a name and its
**Address**, which your router shows. Leave **Access token** empty. Hold the power button as in
step 2, and press **Add** within 30 seconds: the Nanoleaf
[lets nobody in after that](https://support.nanoleaf.me/hc/en-us/articles/41108368751892-API-Authentication-Security).

## Pixel count and layout

LedFx reads the panels and where they hang. Each panel is one LED of the light, and they go
from left to right. Lights without panels, such as strings, have as many LEDs as they report.

## When it doesn't work

- **The panels show nothing.** Set **How LedFx sends to Nanoleaf** to TCP. That is slower.
- **You reset the Nanoleaf.** It has then forgotten LedFx. Open the device under **Devices**, remove
  the stored **Access token** and press **Save**. Hold the power button as in step 2, and within 30
  seconds press **Restart LedFx** in the settings.
