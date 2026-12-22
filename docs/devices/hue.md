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

1. In the Hue app, create an Entertainment area and note its name.
2. Press the link button on the Hue bridge.
3. Within 30 seconds, in LedFx click the big (+) icon and select
   **Add Device**, then select **Hue**.
4. Enter the bridge's IP address or hostname, and the Entertainment area's
   name as the group name. The name match ignores case.
5. Save. LedFx pairs with the bridge, stores the credentials, and reads
   the area's lights.

If the error says to press the link button, press it and add the device
again. If it says to set up the Entertainment area, check the area exists
in the Hue app and that its name matches.

## Pixels

The device has one pixel per channel of the Entertainment area. LedFx
sends 30 frames a second. The **Pixel Order** setting (`pixel_order` in
the config) decides which light each pixel drives:

- `position` (the default for new devices) orders the lights by where you
  placed them in the Entertainment area in the Hue app: left to right by
  x, then by y for lights at the same x, then by z. Lights at exactly the
  same position are ordered by channel number.
- `channel` follows the order the lights were added to the area, which is
  rarely the order they sit in the room.

Devices that LedFx set up before this setting existed keep `channel`, so an
update never rearranges a working setup. Set **Pixel Order** to `position`
on those devices to use the layout. A config written by hand, without an
`entertainment_id`, gets `position`. Set **Pixel Order** to `channel` on
such a device to keep its previous mapping.

If the positions stored for the device are missing or unusable, LedFx
falls back to the channel order and logs a warning.

LedFx reads the Entertainment area's lights and positions when it starts
and when you add the device, and again when you change its bridge address,
username or zone name. Saving other settings does not read them
again. After you add, remove or move lights in the Hue app, restart LedFx.

## Pairing again

If the bridge forgets LedFx, for example after removing LedFx from the Hue
app, LedFx pairs again the next time it starts. Press the link button on the
bridge, then restart LedFx within 30 seconds.

LedFx uses its login only with the bridge that made it. After the bridge was
replaced, or when it has a new certificate, delete the device and add it again,
or give it a new login of that bridge; a client of API v2 can pair again and keep
the device.
