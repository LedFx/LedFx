# A GIF that follows the beat

The effect **Keybeat2d** plays a GIF or another moving picture on a matrix, in time with your music. You
say which of its frames have to come on a beat, and LedFx fits the speed in between.

It needs a light with rows and columns. If you have none, try it with
[a matrix on the screen](dummy_matrix.md#a-matrix-or-more-of-them).

## Try a ready-made one

Open your light, choose **Keybeat2d** under **Matrix**, and press one of its **Presets**. Each has a picture
and its frames on the beat.

## Use your own picture

1. Choose **Keybeat2d**, and press **Default** under **Presets**. That clears what belongs to another
   picture.
2. Press the button beside **Picture**, then **Add your own…**, and choose the file.
   [Pictures](../settings/asset_workflow.md) says which kinds LedFx takes. Until you choose one, you see a
   skull.
3. Switch on **Fill the matrix** to make it as large as the matrix. **Keep the proportions** then keeps
   it from being squeezed.
4. If the picture jumps when it starts again, switch on **Bounce**: it plays to its end, and then
   backwards to the start.

## Put its frames on the beat

Without more, each beat shows the next frame. For a real movement, tell LedFx the frames that have to come
on a beat, such as those where a foot touches the floor.

1. Find their numbers. The first frame is 0. A program that shows the single frames of a picture tells
   you, and so does the [classic page](#pick-the-frames-on-the-classic-page).
2. Type them into **Frames on the beat**, with spaces between them, such as `0 7 14`.
3. Play music and look. Between two of these frames LedFx always takes one beat, so frames that are far
   apart go by faster.

If it doesn't look right yet:

- **It is too fast:** switch on **Half speed**. Then one of your frames comes on every second beat.
- **It stutters where it turns:** with **Bounce**, switch on **Fewer beats at the turn**.
- **Some frames are broken or empty:** type their numbers into **Frames to leave out**. The numbers of the
  others stay as they are.
- **It stands still:** the picture stops while there is no sound. **Test beat**, under **Advanced**, plays a
  steady beat in place of the one in the music, but it needs sound too.

## Keep it

Press **Save as preset**. Every light with this effect can use it then.

## Pick the frames on the classic page

The [classic page](../guide/classic_page.md), at `/classic/`, shows the frames one by one. It has other
names for the same settings.

1. Open the light there. In the field **Beat Frames**, press the button with the pipette.
2. Go through the frames with the slider. The number is below the picture.
3. Press the picture to choose a frame, or once more to leave it out. The chosen ones are marked on the
   slider.
4. Press **Save**.

![The frame picker of the classic page](../_static/howto/keybeat/frame-picker.jpg)
