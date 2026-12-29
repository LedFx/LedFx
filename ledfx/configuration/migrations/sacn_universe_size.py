"""schema_version 21 -> 22: E1.31 devices use at most 512 channels of a universe.

LedFx 2 let people save more, though a universe of E1.31 (sACN) has 512. A device whose
LEDs all fitted into those worked there, and LedFx 3 refuses its settings. With 512 it
gets the same channels as before, and the report says so.

The step is idempotent: a device with 512 channels or fewer is left alone.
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

MOST_CHANNELS = 512

_INT = TypeAdapter(int)


def _channel_count(stored: object) -> int | None:
    """stored as the setting reads it, so a hand-edited "1000" or 1000.0 is 1000;
    None for what it refuses."""
    try:
        return _INT.validate_python(stored)
    except ValidationError:
        return None


def _e131_device(entry: object, report: MigrationReport) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "e131":
        return entry
    device_id = entry.get("id")
    config = entry.get("config")
    # Without an id that can be read, the whole device goes to the quarantine.
    if not isinstance(device_id, str) or not isinstance(config, dict):
        return entry
    channels = _channel_count(config.get("universe_size"))
    if channels is None or channels <= MOST_CHANNELS:
        return entry
    report.add_removed(
        f"devices.{id_in_path(device_id)}.config.universe_size",
        Cause(
            "too_many_channels_in_a_universe",
            f"a universe of E1.31 has at most {MOST_CHANNELS} channels: "
            f"it had {channels}, and has {MOST_CHANNELS} now",
        ),
        thing_with_old_id("device", device_id),
    )
    _LOGGER.info(
        "E1.31 device %s had %d channels in a universe, more than there can be: it now "
        "has %d",
        config.get("name", device_id),
        channels,
        MOST_CHANNELS,
    )
    return {**entry, "config": {**config, "universe_size": MOST_CHANNELS}}


def fit_sacn_universes(
    raw: dict[str, object], report: MigrationReport
) -> dict[str, object]:
    devices = raw.get("devices")
    if not isinstance(devices, list):
        return raw
    return {**raw, "devices": [_e131_device(entry, report) for entry in devices]}
