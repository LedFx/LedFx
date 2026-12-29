# Philips Hue

LedFx lights the lamps of one Entertainment area, through your Hue bridge.

## Setup

You need a Hue bridge on the same network as LedFx.

1. In the Hue app, make an Entertainment area with the lamps that LedFx should light.
2. In LedFx, open **Devices** and press **Add a device**. If the bridge is under **Found
   on your network**, press **Set up**. Otherwise choose **Philips Hue**, type the address
   of the bridge and press **Add**.
3. LedFx asks you to press the round button on top of the bridge. You have a minute.
4. The page of the bridge opens. **What you can add from it** lists its Entertainment areas:
   press **Add** at the one you want. LedFx makes a light for it.

Nothing is listed? Then the bridge has no Entertainment area yet. Make one in the Hue
app and press **Search again**.

## Pixels

Each lamp of the area is one LED of the light in LedFx. So is each part of a lamp that the bridge can
light by itself. LedFx sends 30 frames a second.

**Order of the lamps** says which one comes first:

- **From left to right** goes by where you placed them in the area in the Hue app.
- **As they were added in the Hue app** is what LedFx used before it had this setting. A device
  from that time keeps it until you change it.

Did you add, remove or move lamps in the Hue app? Restart LedFx: it reads them when it starts.

## Pairing again

If the bridge forgets LedFx, for example after you removed LedFx in the Hue app, or after
the bridge was reset, **Devices** says **Needs pairing**. Press **Pair again** there, and
then the button on the bridge. Your lights stay as they are.

The same goes for a new bridge that has the address of the old one. A new bridge at another
address is one more bridge for LedFx: add it with **Add a device**, as above, and then
remove the old one on its page.
