# Philips Hue

LedFx controls the Hue lights in one Entertainment area, through your Hue bridge.

## Setup

You need a Hue bridge on the same network as LedFx.

1. In the Hue app, create an Entertainment area with the Hue lights you want LedFx to control.
2. In LedFx, open **Devices** and press **Add a device**. If the bridge is under **Found
   on your network**, press **Set up**. Otherwise choose **Philips Hue**, type the bridge's
   address and press **Add**.
3. LedFx asks you to press the round button on top of the bridge. You have a minute.
4. The bridge's page opens. **What you can add from it** lists its Entertainment areas:
   press **Add** next to the one you want. LedFx creates a light for it.

If nothing is listed, the bridge doesn't have an Entertainment area yet. Create one in the Hue
app and press **Search again**.

## Pixels

Each Hue light in the area is one LED of the light in LedFx. So is each part of a Hue light that the bridge
can control separately. LedFx sends 30 frames a second.

**Order of the lights**, under **Advanced**, sets which one comes first:

- **From left to right** follows where you placed them in the area in the Hue app.
- **As they were added in the Hue app** is the order LedFx used before this setting existed. Devices
  added back then keep it until you change it.

If you add, remove or move Hue lights in the Hue app, restart LedFx: it reads them when it starts.

## Pairing again

If the bridge forgets LedFx, for example after you removed LedFx in the Hue app, or after
the bridge was reset, **Devices** shows **Needs pairing**. Press **Pair again** there, and
then press the button on the bridge. Your lights stay as they are.

The same applies to a new bridge at the old one's address. A new bridge at a different
address is a separate bridge for LedFx: add it with **Add a device**, as above, and then
remove the old one on its page.
