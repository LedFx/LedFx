"""The step that gives lights with too many LEDs for HyperHDR the format DNRGB."""

import json
from ipaddress import IPv4Address
from pathlib import Path

import numpy as np
import pytest
from ledfx_senders import UDPRealtimeSender

from ledfx.configuration.migrations.hyperhdr_limit import (
    HYPERHDR,
    MOST_LEDS,
    give_long_hyperhdr_lights_dnrgb,
)
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.store import ConfigStore
from ledfx.devices.udp import (
    HYPERHDR_PACKET,
    MOST_HYPERHDR_PIXELS,
    UDPRealtimeDevice,
    check_udp_realtime_config,
)

WALL = {"name": "Wall", "ip_address": "127.0.0.1", "udp_packet_type": HYPERHDR}


def _light(leds: object, **changes: object) -> dict[str, object]:
    config = {**WALL, "pixel_count": leds, **changes}
    return {"id": "wall", "type": "udp", "config": config}


def test_the_step_has_the_limit_and_the_format_of_the_setting() -> None:
    assert (HYPERHDR, MOST_LEDS) == (HYPERHDR_PACKET, MOST_HYPERHDR_PIXELS)


@pytest.mark.parametrize("leds", [600, "600", 600.0])
def test_a_stored_light_with_too_many_leds_loads_with_dnrgb(
    tmp_path: Path, leds: object
) -> None:
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 15,
                "devices": [_light(leds)],
                "flush_on_deactivate": True,
            }
        )
    )
    config = ConfigStore.load(str(tmp_path)).data
    (device,) = config.devices
    assert device.config["udp_packet_type"] == "DNRGB"
    check_udp_realtime_config(UDPRealtimeDevice.Config.model_validate(device.config))
    assert config.migration_report is not None
    report = json.loads((tmp_path / config.migration_report.file).read_text())
    assert report["removed"] == [
        {
            "path": "devices.wall.config.udp_packet_type",
            "reason": "HyperHDR takes 500 LEDs at most, and it has 600. Its format "
            "is DNRGB now, which LedFx sent already",
            "code": "too_many_leds_for_hyperhdr",
            "missing": None,
            "thing": {"kind": "device", "id": "wall"},
        }
    ]


@pytest.mark.parametrize("leds", [501, 1000])
def test_the_light_gets_the_same_bytes_as_before(leds: int) -> None:
    def sent(packet_type: str) -> list[bytes]:
        sender = UDPRealtimeSender._test_sender(
            destination=IPv4Address("127.0.0.1"),
            pixel_count=leds,
            packet_type=packet_type,
            timeout=1,
            minimise_traffic=False,
            mode="capture",
        )
        sender.send(np.arange(leds * 3).reshape(-1, 3) % 256, now=0)
        return [packet for packet, _ in sender._engine.captures()]

    assert sent(HYPERHDR) == sent("DNRGB") != []


@pytest.mark.parametrize(
    "entry",
    [
        _light(MOST_LEDS),
        _light(600, udp_packet_type="DRGB"),
        _light("many"),
        _light(None),
        {**_light(600), "type": "wled"},
        {**_light(600), "id": 7},  # goes to the quarantine
        {"id": "wall", "type": "udp"},
        "not a device",
    ],
)
def test_the_rest_is_left_alone(entry: object) -> None:
    raw: dict[str, object] = {"devices": [entry], "port": 1}
    report = MigrationReport()
    assert give_long_hyperhdr_lights_dnrgb(raw, report) == raw
    assert report.is_empty


def test_a_very_long_id_is_not_in_the_report() -> None:
    report = MigrationReport()
    give_long_hyperhdr_lights_dnrgb(
        {"devices": [{**_light(600), "id": "x" * 101}]}, report
    )
    (removed,) = report.removed
    assert removed["path"] == "devices.....config.udp_packet_type"
    assert removed["thing"] is None


def test_the_step_twice_is_the_step_once() -> None:
    once = give_long_hyperhdr_lights_dnrgb(
        {"devices": [_light(600)]}, MigrationReport()
    )
    assert once == {"devices": [_light(600, udp_packet_type="DNRGB")]}
    report = MigrationReport()
    assert give_long_hyperhdr_lights_dnrgb(once, report) == once
    assert report.is_empty
