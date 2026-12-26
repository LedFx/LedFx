"""schema_version 15 -> 16: UDP Realtime lights with too many LEDs for HyperHDR get DNRGB.

HyperHDR takes 500 LEDs at most. For more, the format "RGB (HyperHDR)" always sent
WLED's DNRGB instead, which HyperHDR doesn't read, and a WLED does. The setting now
refuses more LEDs with that format. Without this step a WLED that was lit by accident
would go dark. With "DNRGB" it gets the same bytes as before, and the report says so.

The step is idempotent: a light with another format, or with 500 LEDs or fewer, is left
alone.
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

# Frozen copies of what ledfx.devices.udp has: a released step never changes, and
# steps don't load device code.
HYPERHDR = "RGB (HyperHDR)"
MOST_LEDS = 500

_INT = TypeAdapter(int)


def _led_count(stored: object) -> int | None:
    """stored as the setting reads it, so a hand-edited "600" or 600.0 is 600;
    None for what it refuses."""
    try:
        return _INT.validate_python(stored)
    except ValidationError:
        return None


def _udp_device(entry: object, report: MigrationReport) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "udp":
        return entry
    device_id = entry.get("id")
    config = entry.get("config")
    # Without an id that can be read, the whole device goes to the quarantine.
    if not isinstance(device_id, str) or not isinstance(config, dict):
        return entry
    leds = _led_count(config.get("pixel_count"))
    if config.get("udp_packet_type") != HYPERHDR or leds is None or leds <= MOST_LEDS:
        return entry
    report.add_removed(
        f"devices.{id_in_path(device_id)}.config.udp_packet_type",
        Cause(
            "too_many_leds_for_hyperhdr",
            f"HyperHDR takes {MOST_LEDS} LEDs at most, and it has {leds}. Its format "
            "is DNRGB now, which LedFx sent already",
        ),
        thing_with_old_id("device", device_id),
    )
    _LOGGER.info(
        "UDP Realtime light %s has %d LEDs, more than HyperHDR takes: its format is "
        "DNRGB now, which LedFx sent already",
        config.get("name", device_id),
        leds,
    )
    return {**entry, "config": {**config, "udp_packet_type": "DNRGB"}}


def give_long_hyperhdr_lights_dnrgb(
    raw: dict[str, object], report: MigrationReport
) -> dict[str, object]:
    devices = raw.get("devices")
    if not isinstance(devices, list):
        return raw
    return {**raw, "devices": [_udp_device(entry, report) for entry in devices]}
