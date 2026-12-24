# How To: Complex Segments

LedFx has two ways to send a frame from a virtual to its devices, and chooses the
quicker one for each virtual itself. You don't have to set anything.

- **Segment by segment.** Each segment costs a little time, however short it is.
  This is the quicker way for most virtuals.
- **All pixels of a device at once**, through a list that says where each pixel goes,
  made when the segments change. Each pixel costs a little more, but the number of
  segments no longer matters. This is the quicker way for a hand-made map with many
  short segments.

LedFx takes the second way for a virtual with 16 segments or more that hold fewer than
40 pixels each on average (gaps don't count), if its mapping is *span*. The lights and
the preview show the same either way.

Measured with one frame of 4,096 pixels on one device (Python 3.14):

| Segments | Segment by segment | At once |
| --- | --- | --- |
| 4 | 0.1 ms | 0.2 ms |
| 256 | 0.3 ms | 0.1 ms |
| 4,096 | 5.2 ms | 0.2 ms |

## The Complex Segments setting

Before LedFx 3.0 you chose the second way yourself, with **Complex Segments** in the
settings of a virtual, on the [classic page](../guide/classic_page.md). The setting is still there and is kept, but it no longer changes
how frames are sent.

While you calibrate a virtual, each segment now always shows its moving pattern. With
the setting on, it used to be one plain colour.

## See how long it takes

If an effect has *diag* on under its advanced settings, LedFx sends the average time of
sending a frame, once a second, to Teleplot.
