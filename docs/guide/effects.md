# Effects and colors

:::{warning}
Rapid changes across a whole light can harm people with photosensitive epilepsy. **Strobe**,
**BPM Strobe**, **Random Flash**, **Drop Pulse**, **Melt and Sparkle**, **Rain**,
**Spotlight**, **Metro**, **Filter**, **Hierarchy** and **Magnitude** can make a whole light
flash. Each one's description says so.
:::

## Choose an effect

On the **Lights** page, press the name of a light. Then press an effect's picture: it
starts right away.

![A light with its effects and their settings](../_static/guide/light.jpg)

- **Search effects** also understands words for what you want to see, such as "tempo".
- The effects under **Matrix** are for lights with rows and columns.
- Those under **Non-Reactive** run without sound.

The effect's settings are beside the pictures, and apply at once. The **i** beside
a setting explains what it does, and **Advanced** holds the ones you rarely need.
**Copy to…** gives other lights the same effect with the same settings.

## Mix effects with the Blender

**Blender** shows two effects at once, using the brightness of a third: the **Foreground** where
the **Mask** is bright, and the **Background** where it's dark. With Texter as the mask, for example,
its text shows in the colors of one effect, over another effect.

Press **Choose an effect** for each of the three. Until all three have one, the light stays dark.
**Change** reopens an effect, with its settings and presets, while the large picture keeps
showing the mix. The arrow above the settings takes you back. **Save as preset** on the Blender's
page saves all three with it.

Any of the three can also show what one of your lights shows: choose **Another light** from
the effects, and then the light.

## Presets

A preset is an effect with its settings, saved under a name. Many come with LedFx. Press
**Save as preset** to save your own: every light that uses this effect can then use it.

If you change the settings of one of your own presets, press the **Update** button with its name, beside
**Save as preset**, to save your changes. The presets that come with LedFx can't be
changed.

## Your own colors

Press **Colors** on the **Lights** page to save colors and gradients under a name. You'll
find them wherever an effect asks for a color. If you change one there, every light
using it follows.

A gradient can also come from a picture: **Take the colors of a picture…**

## Make your own effect

1. Press **Make your own**, on any light.
2. Choose a ready-made effect. You get your own copy.
3. Choose a light and press **Run it**. Change its colors and speed there.

**Blank**, after the ready-made ones, starts with no layers instead: the light shows what
you add, and **Save** asks for a name.

**Run on a light**, beside the effect on the same page, lets you do that later.

**Dancing colors**, one of the ready-made ones, turns the whole light to the next color of the
rainbow on every beat. **Beats for each color** makes it slower, or faster with fractions of a
beat, and **Fade** makes it softer.

Your effects are in every light's list, under **Your effects**. Changes you make on a
light stay with that light. To use them elsewhere too, save them as a preset, or press **Save
these settings to the effect**: every light that runs the effect then uses them, except for any
setting you changed on that light.

### Change its layers

Your own effect is a stack of layers. On a light that runs it, press **Change its
layers**. The light shows your changes as you make them. If you leave without saving, it goes
back to its own effect.

![The layers of an effect, and the settings of one](../_static/guide/layers.jpg)

- **Add a layer** puts another one on the stack. Drag the layers to reorder them, or
  hide one to see what it does.
- **Effect**, the first kind of layer in that list, shows one of LedFx's own effects, such as
  Smoke. Choose a preset or change its settings, just like on a light.
- **Follow**, beside a setting, lets it move with the music. Choose what it follows, such as
  the kick, how far it goes and how quickly.
- **Mask**, under **How it mixes**, shows a layer only where something else is bright, such as inside
  a shape, a text or one of LedFx's own effects. For hard edges instead of soft ones, lower the
  **Cut-off of the mask**.
- **Test beat** plays a beat that only this effect hears, so that you can see what follows
  the sound while no music is playing.
- **Choose settings to show…** picks which settings appear on every light that runs the effect,
  each light with its own values. Those of an effect in a layer are in the list too.
- **Undo** undoes one step at a time.
- **Save** changes the effect for every light that runs it. **Save as new…** leaves the old
  one as it is.

## WLED's own sound effects

A WLED has effects of its own, and those with ♪ or ♫ beside their name follow sound. LedFx can send
them what it hears, so the WLED doesn't need a microphone. To start, open **Devices**, press your WLED, and
press **Set this up** under **Sound for WLED**.
[Let WLED's own sound effects follow LedFx](../howto/wled_sound_effects.md) has all the steps.

## Pictures

Effects such as **Image**, **GIF Player** and **Keybeat2d** show a picture. Press the
picture to choose another, or press **Add your own…**. See
[Pictures and GIFs](../settings/pictures.md).
