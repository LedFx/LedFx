"""A WLED device's HTTP API, as WLEDDevice probes it."""

from unittest.mock import AsyncMock, MagicMock


def fake_wled(led_count: int, rgbw: bool = False) -> MagicMock:
    """Stands in for ledfx.utils.WLED: patch ledfx.devices.wled.WLED with
    return_value=fake_wled(...). It reports led_count LEDs and a build
    without the sync settings API."""
    wled = MagicMock()
    wled.get_config = AsyncMock(
        return_value={
            "name": "WLED",
            "leds": {"count": led_count, "rgbw": rgbw},
            "vid": 1,
        }
    )
    wled.get_sync_settings = AsyncMock()
    wled.get_segments = AsyncMock(return_value=[])
    return wled
