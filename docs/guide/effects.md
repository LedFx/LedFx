# Effects and colors

:::{warning}
Quick changes of a whole light can harm people with photosensitive epilepsy. **Strobe**,
**BPM Strobe**, **Random Flash**, **Drop Pulse**, **Melt and Sparkle**, **Rain**,
**Spotlight**, **Metro**, **Filter**, **Hierarchy** and **Magnitude** can make a whole light
flash. The text of each says so on its page.
:::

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

## Mix effects with the Blender

**Blender** shows two effects at once, by the brightness of a third: the **Foreground** where
the **Mask** is bright, the **Background** where it is dark. Texter as the mask, say, shows
its text in the colors of one effect, over another effect.

Press **Choose an effect** for each of the three. Until all have one, the light stays dark.
**Change** opens an effect again, with its settings and presets, while the large picture goes
on showing the mix. The arrow above the settings leads back. **Save as preset** on the page of
the Blender keeps the three with it.

Any of the three can also show what one of your lights shows: choose **Another light** among
the effects, and then the light.

## Presets

A preset is an effect with its settings, under a name. Many come with LedFx. Press
**Save as preset** to keep yours: every light that uses this effect can then have it.

If you change the settings of one of your own presets, press **Update** and its name, beside
**Save as preset**, to save the changes to it. The presets that come with LedFx can't be
changed.

## Your own colors

Press **Colors** on the **Lights** page to keep colors and gradients under a name. You
find them again wherever an effect asks for one. If you change one there, every light
with it follows.

A gradient can also come from a picture: **Take the colors of a picture…**

## Make your own effect

1. Press **Make your own**, on any light.
2. Choose a ready-made effect. You get your own copy.
3. Choose a light and press **Run it**. Change its colors and speed there.

**Blank**, after the ready-made ones, starts without a layer instead: the light shows what
you add, and **Save** asks for a name.

**Run on a light**, beside the effect on the same page, does that later.

**Dancing colors**, one of the ready-made ones, gives the whole light the next color of the
rainbow on every beat. **Beats for each color** makes it slower, or faster with parts of a
beat, and **Fade** softer.

Your effects are in the list of every light, under **Your effects**. What you change on a
light stays with that light. To use it elsewhere too, save it as a preset, or press **Save
these settings to the effect**: every light that runs the effect gets them then, except where you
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
- **Choose settings to show…** says which settings every light offers that runs the effect,
  each with values of its own.
- **Undo** takes back one thing at a time.
- **Save** changes the effect for every light that runs it. **Save as new…** leaves the old
  one as it is.

## WLED's own sound effects

A WLED has effects of its own, and those with ♪ or ♫ beside their name follow sound. LedFx can tell
them what it hears, so the WLED needs no microphone. To begin, open **Devices**, press your WLED, and
press **Set this up** under **Sound for WLED**.
[Let WLED's own sound effects follow LedFx](../howto/wled_sound_effects.md) has all the steps.

## Pictures

Effects such as **Image**, **GIF Player** and **Keybeat2d** show a picture. Press the
one they show to choose another, or **Add your own…**. See
[Pictures](../settings/asset_workflow.md).
