# How a frame reaches the devices

For developers. LedFx has two ways to send a frame from a virtual to its devices, and picks the quicker one
for each virtual automatically:

- **Segment by segment.** Each segment costs a little time, however short it is. This is the quicker way for
  most virtuals.
- **All pixels of a device at once**, using a list of where each pixel goes. The list is built when the
  segments change. Each pixel costs a little more, but the number of segments doesn't matter.

LedFx uses the second way for a virtual with 16 or more segments that average fewer than 40 pixels each,
if its mapping is *span*. Gaps don't count. See `AT_ONCE_FROM_SEGMENTS` in `ledfx/virtuals.py`.

The lights and the preview must look the same either way, so any change to what
`_flush_by_segment` does for *span* needs the same change in `_flush_at_once`.

Before LedFx 3.0.0, a virtual's `complex_segments` setting chose the second way. LedFx still stores it for
API v1, but it no longer does anything. API v2 doesn't have it.

If a virtual's effect has **Show the frame rate** on, LedFx sends the average time it takes to send a frame to
the port of Teleplot, a VS Code extension, once a second.
