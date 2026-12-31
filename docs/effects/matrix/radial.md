# Radial

Bends what another light shows into a circle, a star or a spiral on your matrix. The first LED of
the other light is in the middle, and its last LED is at the edge.

![Ten shapes of the same rainbow](../../_static/effects/matrix/radial/shapes.jpg)

## Set it up

1. You need a second light for the effect to take its picture from. A strip that only shows on screen is enough: add a
   [dummy device](../../guide/try_without_lights.md#a-matrix-or-more-of-them) with 128 LEDs. The number doesn't have to
   match the matrix.
2. Give that light an effect. One that follows the music, such as **Scan** or **Energy**, makes the
   shape move with it.
3. Give your matrix the effect **Radial**, and choose the other light as **Source light**.

## The shapes

The picture above shows a light with the **Gradient** effect in ten shapes. In the upper row, from left to
right:

1. **Edges** 0: a circle
2. **Edges** 1: straight lines from the middle to both sides
3. **Edges** 2: an oval
4. **Edges** 3: a triangle
5. **Edges** 5: a shape with five corners. **Edges** goes up to 8

In the lower row:

1. **Edges** 5, **Straight edges** off: round petals instead of corners
2. **Edges** 5, **Star** a little below 0: a star
3. **Edges** 5, **Star** above 0: a star with its points where the other one has its hollows
4. **Twist** 1: a spiral
5. **Twist** 3: a spiral with three arms

**Star** needs **Straight edges** and at least three edges. With a **Twist** that isn't a whole number, the
two ends of the spiral don't meet, and you see a line there.

## Turn and move it

- **Rotation** turns the shape to a fixed angle.
- **Spin** turns it with the sound: the louder, the faster. Below 0, it turns the other way.
  **Frequency range** is the part of the sound that it follows.
- **Middle, from left to right** and **Middle, from top to bottom** move the middle, as far as a corner of
  the matrix.
