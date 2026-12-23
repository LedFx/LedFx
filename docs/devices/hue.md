# Philips Hue Device

LedFx streams to **Philips Hue** lights through the bridge's Entertainment
API: frames go to the bridge over an encrypted DTLS connection on UDP, and
the bridge drives every light in one Entertainment area.

## Requirements

- A Hue bridge on the same network as LedFx.
- An Entertainment area set up in the Hue app, containing the lights you
  want LedFx to drive.

Hue works on every Python version LedFx supports. No extra system package
is needed.

## Setup

1. In the Hue app, create an Entertainment area.
2. In LedFx, open **Devices** and press **Add a device**. If the bridge is under **Found
   on your network**, press **Set up**. Otherwise choose **Philips Hue**, type the address
   of the bridge and press **Connect**.
3. LedFx asks you to press the round button on top of the bridge. You have a minute.
4. The page of the bridge opens. **What is behind it** lists its Entertainment areas:
   press **Add** at the one you want. LedFx makes a light for it.

Nothing is listed? Then the bridge has no Entertainment area yet. Make one in the Hue
app and press **Look again**.

## Pixels

The device has one pixel per channel of the Entertainment area. LedFx
sends 30 frames a second. The **Pixel order** setting (`pixel_order` in
the config) decides which light each pixel drives:

- `position` (the default for new devices) orders the lights by where you
  placed them in the Entertainment area in the Hue app: left to right by
  x, then by y for lights at the same x, then by z. Lights at exactly the
  same position are ordered by channel number.
- `channel` follows the order the lights were added to the area, which is
  rarely the order they sit in the room.

Devices that LedFx set up before this setting existed keep `channel`, so an
update never rearranges a working setup. Set **Pixel order** to `position`
on those devices to use the layout. A config written by hand, without an
`entertainment_id`, gets `position`. Set **Pixel order** to `channel` on
such a device to keep its previous mapping.

If the positions stored for the device are missing or unusable, LedFx
falls back to the channel order and logs a warning.

LedFx reads the Entertainment area's lights and positions when it starts
and when you add the device, and again when you change its bridge address,
username or zone name. Saving other settings does not read them
again. After you add, remove or move lights in the Hue app, restart LedFx.

## Pairing again

If the bridge forgets LedFx, for example after you removed LedFx in the Hue app, or after
the bridge was reset, **Devices** says **Needs pairing**. Press **Pair again** there and
once more on the page of the bridge, and then the button on the bridge. Your lights stay
as they are.

The same goes for a new bridge that has the address of the old one. A new bridge at another
address is one more bridge for LedFx: add it with **Add a device**, as above, and then
remove the old one on its page.
