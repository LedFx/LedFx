"""schema_version 6 -> 7: Govee lights keep at most 255 segments.

A Govee frame counts its segments in one byte, so a light stored with more
never streamed, and the setting now refuses more. Without this step such a
light would load with the default of 1, one colour on the whole lamp. It
gets 255 instead, which keeps most of the effect, and the report says so.

The step is idempotent: a light with 255 or fewer is left alone.
"""

import logging

from pydantic import TypeAdapter, ValidationError

from ledfx.configuration.migrations.report import (
    Cause,
    MigrationReport,
    id_in_path,
    thing_with_old_id,
)

_LOGGER = logging.getLogger(__name__)

# A frozen copy of ledfx.devices.govee.MAX_SEGMENTS: a released step never
# changes, and steps don't load device code.
MOST_SEGMENTS = 255

_INT = TypeAdapter(int)


def _segment_count(stored: object) -> int | None:
    """stored as the setting reads it, so a hand-edited "300" or 300.0 is 300;
    None for what it refuses."""
    try:
        return _INT.validate_python(stored)
    except ValidationError:
        return None


def _govee_device(entry: object, report: MigrationReport) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "govee":
        return entry
    device_id = entry.get("id")
    config = entry.get("config")
    # Without an id that can be read, the whole device goes to the quarantine.
    if not isinstance(device_id, str) or not isinstance(config, dict):
        return entry
    segments = _segment_count(config.get("pixel_count"))
    if segments is None or segments <= MOST_SEGMENTS:
        return entry
    report.add_removed(
        f"devices.{id_in_path(device_id)}.config.pixel_count",
        Cause(
            "too_many_segments",
            f"a Govee light has at most {MOST_SEGMENTS} segments: "
            f"it had {segments}, and has {MOST_SEGMENTS} now",
        ),
        thing_with_old_id("device", device_id),
    )
    _LOGGER.info(
        "Govee light %s had %d segments, more than a frame can hold: it now has %d",
        config.get("name", device_id),
        segments,
        MOST_SEGMENTS,
    )
    return {**entry, "config": {**config, "pixel_count": MOST_SEGMENTS}}


def fit_govee_segments(
    raw: dict[str, object], report: MigrationReport
) -> dict[str, object]:
    devices = raw.get("devices")
    if not isinstance(devices, list):
        return raw
    return {**raw, "devices": [_govee_device(entry, report) for entry in devices]}
