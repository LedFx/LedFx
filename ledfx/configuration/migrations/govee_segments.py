"""schema_version 6 -> 7: Govee lights keep at most 255 segments.

A Govee frame counts its segments in one byte, so a light stored with more
never streamed, and the setting now refuses more. Without this step such a
light would load with the default of 1, one colour on the whole lamp. It
gets 255 instead, which keeps most of the effect.

The step is idempotent: a light with 255 or fewer is left alone.
"""

import logging

_LOGGER = logging.getLogger(__name__)

# A frozen copy of ledfx.devices.govee.MAX_SEGMENTS: a released step never
# changes, and steps don't load device code.
MOST_SEGMENTS = 255


def _govee_device(entry: object) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "govee":
        return entry
    config = entry.get("config")
    if not isinstance(config, dict):
        return entry
    segments = config.get("pixel_count")
    if (
        not isinstance(segments, int)
        or isinstance(segments, bool)
        or segments <= MOST_SEGMENTS
    ):
        return entry
    _LOGGER.info(
        "Govee light %s had %d segments, more than a frame can hold: it now has %d",
        config.get("name", entry.get("id")),
        segments,
        MOST_SEGMENTS,
    )
    return {**entry, "config": {**config, "pixel_count": MOST_SEGMENTS}}


def fit_govee_segments(raw: dict[str, object]) -> dict[str, object]:
    devices = raw.get("devices")
    if not isinstance(devices, list):
        return raw
    return {**raw, "devices": [_govee_device(entry) for entry in devices]}
