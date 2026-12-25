# How a frame gets to the devices

For developers. LedFx has two ways to send a frame from a virtual to its devices, and chooses the quicker one
for each virtual itself:

- **Segment by segment.** Each segment costs a little time, however short it is. This is the quicker way for
  most virtuals.
- **All pixels of a device at once**, through a list that says where each pixel goes. It is made when the
  segments change. Each pixel costs a little more, but the number of segments doesn't matter.

LedFx takes the second way for a virtual with 16 segments or more that hold fewer than 40 pixels each on
average, if its mapping is *span*. Gaps don't count. See `AT_ONCE_FROM_SEGMENTS` in `ledfx/virtuals.py`.

The lights and the preview have to show the same either way. So a change to what
`_flush_by_segment` does for *span* needs the same one in `_flush_at_once`.

The setting `complex_segments` of a virtual chose the second way before LedFx 3.0.0. LedFx still stores it for
API v1, but it changes nothing any more. API v2 doesn't have it.

If the effect of a virtual has **Show the frame rate** on, LedFx sends the average time of sending a frame to
the port of the VS Code extension Teleplot, once a second.
