"""An effect with diagnostics on tells what its WLED said of itself last, and doesn't ask
it again for that."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.devices.wled import WLEDDevice
from ledfx.effects.utils.logsec_helper import LogSecHelper
from tests.test_utilities.device_context import device_context
from tests.test_utilities.virtuals_core import cfg, running_core

STRIP = VirtualId("matrix")  # the device's own


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def a_second_later(helper: LogSecHelper) -> None:
    helper.log_sec(helper.lasttime + 1.0)


def test_it_tells_what_the_wled_said_last(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({"diag": True}), fallback=None)
    virtual = ledfx.virtuals.get_or_raise(STRIP)
    helper = virtual.active_effect.logsec
    config = {"name": "Shelf", "ip_address": "192.0.2.7", "pixel_count": 30}
    wled = WLEDDevice(
        device_context(loop=ledfx.loop), WLEDDevice.Config.model_validate(config)
    )
    wled._type = "wled"  # as the registry sets it
    ledfx.devices._objects[virtual.is_device] = wled

    a_second_later(helper)
    assert helper.phy.name is None
    wled.keep_answer({"name": "Shelf", "leds": {"fps": 42}, "wifi": {"rssi": -61}}, 1.0)
    a_second_later(helper)
    phy = helper.phy
    assert (phy.name, phy.fps, phy.rssi) == ("Shelf", 42, -61)
    wled.keep_answer({"name": "Shelf", "leds": {"fps": 40}}, 2.0)
    a_second_later(helper)
    assert (helper.phy.fps, helper.phy.rssi) == (40, None)
