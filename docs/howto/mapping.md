# How To: Map LEDs onto a Matrix

Not every LED layout is a panel with neat rows and columns. The matrix editor lets
you place LEDs from any of your devices, one by one or in runs, on the cells of a
grid. An effect is drawn on the whole grid, and each LED shows the cell it sits on.

Use it for a strip that bends around a room, letters made of LEDs, or several
devices that together make one picture. If your panels only need stacking on top of
each other, segments are simpler: see [How to: Create and Edit Virtuals](virtuals.md).

## Create the virtual

Add your devices to LedFx first. Then, on the **Devices** page:

1.  Click the large **+** at the bottom and select **Add Virtual**.
2.  Give the virtual a name.
3.  Turn on **Complex Segments**. A hand-made map has many small segments, and
    [Complex Segments](complex_segments.md) draws those faster. Without it, the
    matrix editor closes each time you save.
4.  Set **Rows** to 2 or more. This is what makes the virtual a matrix; you set the
    real size in the next step.
5.  Click **Add & Setup Segments**.

![The Add Virtual Device dialog, with Complex Segments on and Rows set to 2](/_static/howto/mapping/add_virtual.png)

The matrix editor opens. A red message, "Cannot activate, no configured device
segments", can appear here. It only means that no LED is on the grid yet.

## Set the size of the grid

1.  Click **Save Changes**, the disk at the bottom. The size is locked while there
    are unsaved changes; a red disk means that there are some.
2.  Click the gear at the bottom left, and set **Rows** and **Columns**.
3.  Click **Save Changes** again.

![The matrix editor with an empty grid of 8 rows and 15 columns](/_static/howto/mapping/size.png)

**Choose the size before you place LEDs.** Changing it later empties the grid, and the
editor can save the empty grid before you click **Save Changes**. Your map is then gone.

The grid can be larger than the number of LEDs you have. Cells without an LED stay
empty.

If LedFx says **Not enough Pixels**, the grid has more cells than the browser is set
to show. This is only about the preview in the browser, not about your LEDs. Choose a
higher number there, or click **OK** to go on.

## Place your LEDs

In the **Pan** tab, zoom with the mouse wheel and move the grid by dragging it.

1.  Right-click the empty cell where the first LED goes.
2.  Select the **Device**.
3.  Select the **Pixel**, or turn on **Assign multiple** to place a run of LEDs.
4.  For a run, choose the **Fill Direction** and the first and last LED. LEDs are
    counted from 0.
5.  Click **Save** in the dialog. This puts the LEDs on the grid.
6.  Click **Save Changes** at the bottom. This stores the map in LedFx.

![The Assign Pixel dialog, set to place LEDs 0 to 19 of the ceiling strip as a snake](/_static/howto/mapping/assign.png)

The first word of a **Fill Direction** (**Right**, **Down**) is the way the run goes,
and the second is where it continues at the edge of the grid. **Linear** starts every
line from the same side. **Snake** turns around at the end of each line, like a strip
that is folded back and forth.

Here LEDs 0 to 19 start in row 2, column 3, with **Snake Right Down**. The run reaches
the edge at LED 12, goes down a row and comes back:

![LEDs 0 to 12 go right along row 2, and LEDs 13 to 19 come back along row 3](/_static/howto/mapping/mapped.png)

Repeat this for the other LEDs and devices. A run replaces the LEDs that are already on
its cells. A **Snake** also mirrors every second line from its start to the edge of the
grid, with all LEDs on it, even beyond the end of the run. So look over the whole grid
before you click **Save Changes**.

## Change the map

Right-click a cell that has an LED to edit it, to move it, or to clear it. A run that
you placed together is a group, which you can move or clear as a whole. The **Move
Pixel** and **Move Group** tabs let you drag LEDs to another place.

Groups change when you open the editor again: each line of a snake is then a group of
its own, and a run that goes up or down falls apart into single LEDs.

To come back to the editor later, open the arrow menu on the virtual's card on the
**Devices** page and select **Edit Virtual**.

## Use it

Go back to the **Devices** page, click the virtual and choose an effect. The effects
under **Matrix** use both the rows and the columns.
