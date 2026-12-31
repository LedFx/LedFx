# A GIF that follows the beat

The **Keybeat2d** effect plays a GIF or another moving picture on a matrix, in time with your music. You
choose which of its frames should land on a beat, and LedFx adjusts the speed in between.

It needs a light with rows and columns. If you don't have one, try it with
[a matrix on the screen](../guide/try_without_lights.md#a-matrix-or-more-of-them).

## Try a ready-made one

Open your light, choose **Keybeat2d** under **Matrix**, and press one of its **Presets**. Each comes with a picture
and its frames on the beat.

## Use your own picture

1. Choose **Keybeat2d**, and press **Default** under **Presets**. That clears the settings left from another
   picture.
2. Press the button next to **Picture**, then **Add your own…**, and choose the file.
   [Pictures and GIFs](../settings/pictures.md) lists the kinds LedFx accepts. Until you choose one, you see a
   flame.
3. Switch on **Fill the matrix** to make it as large as the matrix. **Keep the proportions** then stops
   it from being squashed.
4. If the picture jumps when it starts over, switch on **Bounce**: it plays to the end, and then
   backwards to the start.

## Put its frames on the beat

By default, each beat shows the next frame. For realistic movement, tell LedFx which frames should land
on a beat, such as the ones where a foot touches the floor.

1. Find their numbers. The first frame is 0. Any program that shows the individual frames of a picture
   can tell you.
2. Type them into **Frames on the beat**, separated by spaces, such as `0 7 14`.
3. Play some music and watch. LedFx always takes one beat between two of these frames, so frames that are far
   apart go by faster.

If it doesn't look right yet:

- **It's too fast:** switch on **Half speed**. Then your frames land on every other beat.
- **It stutters where it turns:** with **Bounce**, switch on **Fewer beats at the turn**.
- **Some frames are broken or empty:** type their numbers into **Frames to leave out**. The other frames keep
  their numbers.
- **It stands still:** the picture stops when there's no sound. **Test beat**, under **Advanced**, plays a
  steady beat instead of the one in the music, but it needs sound too.

## Keep it

Press **Save as preset**. Then every light with this effect can use it.
