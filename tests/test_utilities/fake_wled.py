"""A WLED device's HTTP API, as WLEDDevice probes it."""

from typing import TypedDict
from unittest.mock import AsyncMock, MagicMock


class LedInfo(TypedDict):
    count: int
    rgbw: bool


class WLEDInfo(TypedDict):
    """The part of WLED's /json/info reply that WLEDDevice reads."""

    name: str
    leds: LedInfo
    vid: int


def wled_info(led_count: int, rgbw: bool = False) -> WLEDInfo:
    """The info a WLED device with led_count LEDs reports: a build
    without the sync settings API."""
    return {"name": "WLED", "leds": {"count": led_count, "rgbw": rgbw}, "vid": 1}


def fake_wled(led_count: int, rgbw: bool = False) -> MagicMock:
    """Stands in for ledfx.utils.WLED: patch ledfx.devices.wled.WLED with
    return_value=fake_wled(...). It reports wled_info(led_count, rgbw)."""
    wled = MagicMock()
    wled.get_config = AsyncMock(return_value=wled_info(led_count, rgbw))
    wled.get_sync_settings = AsyncMock()
    wled.get_segments = AsyncMock(return_value=[])
    return wled
