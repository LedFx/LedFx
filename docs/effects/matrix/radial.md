# Radial

Bends what another light shows into a circle, a star or a spiral on your matrix. The first LED of
the other light is in the middle, and its last one at the edge.

![Ten shapes of the same rainbow](../../_static/effects/matrix/radial/shapes.jpg)

## Set it up

1. You need a second light for the effect to take its picture from. A strip on the screen is enough: add a
   [dummy device](../../howto/dummy_matrix.md#a-matrix-or-more-of-them) with 128 LEDs. The number needn't
   fit the matrix.
2. Give that light an effect. One that follows the music, such as **Scan** or **Energy**, makes the
   shape move with it.
3. Give your matrix the effect **Radial**, and choose the other light as **Source light**.

## The shapes

The picture above has a light with the effect **Gradient** in ten shapes. In the upper row, from left to
right:

1. **Edges** 0: a circle
2. **Edges** 1: straight lines from the middle to both sides
3. **Edges** 2: an oval
4. **Edges** 3: a triangle
5. **Edges** 5: a shape with five corners. It goes up to 8

In the lower row:

1. **Edges** 5, **Straight edges** off: round leaves in place of corners
2. **Edges** 5, **Star** a little below 0: a star
3. **Edges** 5, **Star** above 0: a star whose points are where the other has its hollows
4. **Twist** 1: a spiral
5. **Twist** 3: a spiral with three arms

**Star** needs **Straight edges** and three edges or more. With a **Twist** that isn't a whole number, the
two ends of the spiral don't meet, and you see a line there.

## Turn and move it

- **Rotation** turns the shape, and it stays there.
- **Spin** turns it with the sound: the louder, the faster. Below 0 it goes the other way round.
  **Frequency range** is the part of the sound that it follows.
- **Middle, from left to right** and **Middle, from top to bottom** move the middle, up to a corner of
  the matrix.
