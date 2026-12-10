"""OpenRGB zones become per-zone virtuals with the device's global LED ranges."""

import asyncio
from types import SimpleNamespace

from openrgb.utils import ControllerParsingError

from ledfx.devices.openrgb import OpenRGB


def _zone(name: str, first: int, count: int) -> SimpleNamespace:
    # Shape of a live openrgb.orgb.Zone: no start_idx, LEDs carry global ids.
    return SimpleNamespace(
        name=name, leds=[SimpleNamespace(id=first + i) for i in range(count)]
    )


def _device(*zones: tuple[str, int]) -> SimpleNamespace:
    built, first = [], 0
    for name, count in zones:
        built.append(_zone(name, first, count))
        first += count
    return SimpleNamespace(zones=built, leds=[None] * first)


def test_zone_layout_uses_global_led_ids() -> None:
    corsair = _device(("Corsair RGB Header 1", 32), ("Corsair RGB Header 2", 16))
    assert OpenRGB._zone_layout(corsair) == [
        ("Corsair RGB Header 1", 0, 32),
        ("Corsair RGB Header 2", 32, 16),
    ]


def test_zone_layout_skips_empty_zones() -> None:
    board = _device(("D_LED1", 8), ("Unconfigured", 0), ("LED_C1", 1))
    assert OpenRGB._zone_layout(board) == [("D_LED1", 0, 8), ("LED_C1", 8, 1)]


def _fake(zones, device_flag=False, global_flag=False) -> SimpleNamespace:
    calls: list[tuple] = []
    fake = SimpleNamespace(
        config=SimpleNamespace(create_segments=device_flag, icon_name="mdi:chip"),
        _ledfx=SimpleNamespace(
            config=SimpleNamespace(openrgb_create_segments=global_flag)
        ),
        _zones=zones,
        sub_v=lambda *args: calls.append(args),
    )
    return fake, calls


def test_postamble_creates_one_virtual_per_zone() -> None:
    fake, calls = _fake([("A", 0, 32), ("B", 32, 16)], global_flag=True)
    asyncio.run(OpenRGB.add_postamble(fake))
    assert calls == [
        ("A", "mdi:chip", [[0, 31]], 1),
        ("B", "mdi:chip", [[32, 47]], 1),
    ]


def test_postamble_device_flag_alone_is_enough() -> None:
    fake, calls = _fake([("A", 0, 8), ("B", 8, 8)], device_flag=True)
    asyncio.run(OpenRGB.add_postamble(fake))
    assert len(calls) == 2


def test_postamble_needs_a_flag() -> None:
    fake, calls = _fake([("A", 0, 8), ("B", 8, 8)])
    asyncio.run(OpenRGB.add_postamble(fake))
    assert calls == []


def test_postamble_skips_single_zone_devices() -> None:
    fake, calls = _fake([("DRAM", 0, 8)], device_flag=True, global_flag=True)
    asyncio.run(OpenRGB.add_postamble(fake))
    assert calls == []


def test_initialize_survives_unparseable_controller(monkeypatch) -> None:
    async def resolved(self) -> None:
        return None

    def broken(self):
        raise ControllerParsingError("bad packet")

    set_values: list[dict] = []
    monkeypatch.setattr(OpenRGB.__mro__[1], "async_initialize", resolved)
    monkeypatch.setattr(OpenRGB, "_read_layout", broken)
    monkeypatch.setattr(OpenRGB, "name", "x", raising=False)
    monkeypatch.setattr(
        OpenRGB, "_set_config_values", lambda self, **kw: set_values.append(kw)
    )
    device = OpenRGB.__new__(OpenRGB)
    device.ip_address, device.port, device._zones = "127.0.0.1", 6742, []
    asyncio.run(device.async_initialize())
    assert set_values == []
    assert device._zones == []
