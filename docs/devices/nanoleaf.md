# Nanoleaf

LedFx controls Nanoleaf panels, and other Nanoleaf lights with Wi-Fi, over your network. It can't control ones
that only have Bluetooth or Thread.

We haven't tested every model. If yours doesn't work, tell us on [Discord](https://discord.gg/xyyHEquZKQ).

## Setup

1. In LedFx, open **Devices** and press **Add a device**. The Nanoleaf is under **Found on your
   network**, with the name printed on it, such as "Canvas ADF9". Press **Set up** beside it.
2. Hold the Nanoleaf's power button for 5 to 7 seconds, until its lights flash. You
   have a minute. For a Skylight, choose **Connect to API** in the device's settings in
   the Nanoleaf app instead.
3. LedFx adds it, creates a light for it and opens that light.

Not in the list? Choose **Nanoleaf** under **Choose a type**. Type a name and its
**Address**, which your router shows. Leave **Access token** empty. Hold the power button as in
step 2, then press **Add** within 30 seconds: after that, the Nanoleaf
[won't accept a new pairing](https://support.nanoleaf.me/hc/en-us/articles/41108368751892-API-Authentication-Security).

## Pixel count and layout

LedFx reads the panels and their positions. Each panel is one LED of the light, in order
from left to right. Lights without panels, such as strings, have as many LEDs as they report.

## When it doesn't work

- **The panels show nothing.** Under **Advanced**, set **How LedFx sends to Nanoleaf** to TCP. That is slower.
- **You reset the Nanoleaf.** It has forgotten LedFx. Open the device under **Devices**, remove
  the stored **Access token** and press **Save**. Hold the power button as in step 2, then within 30
  seconds press **Restart LedFx** in the settings.
