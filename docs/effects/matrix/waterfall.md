# Waterfall

Shows the sound of the last few seconds. Each column is one part of the sound, from bass to treble. New
sounds appear at the top and fall down.

![Red, green and blue marks that fall](../../_static/effects/matrix/waterfall/rgb.webp)

The color shows how loud a sound is. The start of the **Gradient** is silence, and its end is the loudest
sound. So with a gradient that starts with black, quiet parts stay dark, as in the preset **RGB**
above.

## Settings

- **Bars** is how many columns there are. More bars than your matrix has LEDs across don't show anything extra.
- **Time to fall (seconds)** is how long a sound stays on the matrix.
- **Fall from the middle**: new sounds appear in the middle and move toward the top and the bottom.
  The presets **Dark Sky** and **Ocean View** do that.
- **Fade out** makes sounds fade into the **Background color** as they move. With the slider
  in the middle, they're gone by the time they reach the edge, and with the slider at the end, they're gone halfway.
- **Loudest value, not the average**, under **Advanced**, shows short, sharp sounds better.

**Background color** and **Background brightness** are under **Advanced** here, and only appear with
**Fade out**. **Lowest frequency (Hz)** and **Highest frequency (Hz)** in the
**Light settings**, under **Advanced**, set which sounds the columns cover.
