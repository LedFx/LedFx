# Effects and colours

## Choose an effect

On the **Lights** page, press the name of a light. Then press a picture: the effect
starts at once.

![A light with its effects and their settings](../_static/guide/light.jpg)

- **Search effects** also takes words for what you want to see, such as "tempo".
- The effects under **Matrix** are for lights with rows and columns.
- Those under **Non-Reactive** go on without sound.

The settings of the effect are beside the pictures, and count at once. The **i** beside
a setting tells what it does, and **Advanced** has those that you rarely need.
**Copy to…** gives other lights the same effect with the same settings.

:::: note
::: title
Note
:::

Quick changes of a whole light can harm people with photosensitive epilepsy. **Strobe**,
**BPM Strobe**, **Random Flash**, **Drop Pulse**, **Melt and Sparkle**, **Rain**,
**Spotlight**, **Metro**, **Filter**, **Hierarchy** and **Magnitude** can make a whole light
flash.
::::

## Presets

A preset is an effect with its settings, under a name. Many come with LedFx. Press
**Save as preset** to keep yours: every light that uses this effect can then have it.

## Your own colours

Press **Colours** on the **Lights** page to keep colours and gradients under a name. You
find them again wherever an effect asks for one. If you change one there, every light
with it follows.

A gradient can also come from a picture: **Take the colours of a picture…**

## Make your own effect

1. Press **Make your own**, on any light.
2. Choose a ready-made effect. You get your own copy.
3. Choose a light and press **Run it**. Change its colours and speed there.

**Blank**, after the ready-made ones, starts without a layer instead: the light shows what
you add, and **Save** asks for a name.

**Run on a light**, beside the effect on the same page, does that later.

**Dancing colours**, one of the ready-made ones, gives the whole light the next colour of the
rainbow on every beat, as in the Caramelldansen videos. **Beats for each colour** makes it
slower, or faster with parts of a beat, and **Fade** softer.

Your effects are in the list of every light, under **My effects**. What you change on a
light stays with that light. To use it elsewhere too, save it as a preset, or press **Keep
these settings in it**: every light that runs the effect gets them then, except where you
have set one otherwise on that light.

### Change its layers

An effect of your own is a stack of layers. On a light that runs it, press **Change its
layers**. The light tries out what you do. Its own effect comes back when you leave without
saving.

![The layers of an effect, and the settings of one](../_static/guide/layers.jpg)

- **Add a layer** puts another one on the stack. Drag the layers into another order, or
  hide one to see what it does.
- **Follow**, beside a setting, lets it move with the music. Choose what it follows, such as
  the kick, how far it goes and how quickly.
- **Test beat** plays a beat that only this effect hears, to see what follows the sound
  while no music plays.
- **Settings on the light…** chooses which settings every light offers that runs the effect,
  each with values of its own.
- **Undo** takes back one thing at a time.
- **Save** changes the effect for every light that runs it. **Save as new…** leaves the old
  one as it is.

## WLED's own sound effects

A WLED has effects of its own, and those with ♪ or ♫ beside their name follow sound. LedFx
can tell them what it hears, so the WLED needs no microphone.

1. Open **Devices** and press your WLED. Under **Sound for WLED**, press **Set this up**, and
   then **Connect**. If you have it already, press its name there, and switch it on.
2. Check which WLEDs are chosen to get the sound. The first time, those that LedFx has are
   chosen already. For one that comes to LedFx later, look here again.
3. Each says how it is. If it still needs something, press **Set it up**: LedFx shows
   beforehand what it changes in the WLED. If only a restart is missing, the button is
   **Restart it**.
4. Switch all lights that use this WLED off in LedFx, or it shows what LedFx draws. Then
   press **Choose its effect**. The list has the effects that follow the sound, and with
   **All** the others too. An effect comes with its own speed and settings, as in WLED: what
   you had set there before is gone.

**Set it up** and **Restart it** restart the WLED. That takes some seconds, or a few minutes
until it is back in the Wi-Fi, and you can leave the page meanwhile. After that it shows what
it shows whenever you switch it on: an effect or a colour that isn't saved in it is gone.
**Choose its effect** doesn't save one either. You can do that in WLED, as a preset.

[Let WLED's own sound effects follow LedFx](../howto/wled_sound_effects.md) says which WLEDs can
do it, and what helps if they don't follow.

## Pictures

Effects such as **Image**, **GIF Player** and **Keybeat2d** show a picture. Press the
one they show to choose another, or **Add your own…**. See
[Pictures](../settings/asset_workflow.md).
