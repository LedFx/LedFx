"""Gaps in a virtual: pixels of its effect that go to no device (the empty
cells of a matrix). A segment is a gap when its device is "gap", or the
"gap-<virtual id>" that the 2.1.9 and 2.2.0 frontends send."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import Segment, VirtualConfig
from ledfx.devices import Device
from ledfx.errors import Invalid
from ledfx.virtuals import MAX_GAP_PIXELS, Virtual
from tests.test_api_validation_responses import _devices
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    install_virtuals,
    no_render,
    stop_virtuals,
)

SIGN = VirtualIdStr("sign")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A device "strip" (50 px), and the virtual "sign" on its first 10."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = install_virtuals(fake_ledfx())
    _devices(core)._objects = {}
    add_device(core, "strip", {"pixel_count": 50})
    add_virtual(core, "sign", "Sign", [["strip", 0, 9, False]])
    yield core
    stop_virtuals(core)


def add_device(core: MagicMock, device_id: str, config: dict[str, object]) -> Device:
    """Add a UDP device when config has an address, else a dummy."""
    device = core.devices.create(
        id=DeviceIdStr(device_id),
        type="udp" if "ip_address" in config else "dummy",
        config={"name": device_id, **config},
        context=context_of_core(core),
    )
    assert isinstance(device, Device)
    return device


@pytest.mark.parametrize("complex_segments", [False, True])
@pytest.mark.parametrize("gap", ["gap", "gap-sign", "gap-with-a-device"])
def test_a_gap_takes_pixels_and_lights_nothing(
    ledfx: MagicMock, gap: str, complex_segments: bool
) -> None:
    """Both forms, with and without the dummy device that the frontends
    make, put the same pixels on the strip."""
    if gap == "gap-with-a-device":
        add_device(ledfx, gap, {"pixel_count": 4096})
    ledfx.virtuals.set_config(
        SIGN, VirtualConfig(name="Sign", complex_segments=complex_segments)
    )
    ledfx.virtuals.set_segments(
        SIGN,
        [
            Segment("strip", 0, 4, False),
            Segment(gap, 5, 14, False),
            Segment("strip", 5, 9, True),
        ],
    )
    ledfx.virtuals.set_effect(SIGN, "singleColor", cfg({}))
    sign = ledfx.virtuals.get_or_raise(SIGN)
    assert sign.pixel_count == 20

    each_pixel_its_index = np.repeat(np.arange(20.0)[:, np.newaxis], 3, axis=1)
    sign.flush(each_pixel_its_index)

    strip = ledfx.devices.get("strip")
    on_the_strip = strip.assemble_frame()[:10, 0]
    assert list(on_the_strip) == [0, 1, 2, 3, 4, 19, 18, 17, 16, 15]
    assert sign.refresh_rate == strip.max_refresh_rate


@pytest.mark.parametrize(
    ("device_id", "config"),
    [
        ("gap", {"pixel_count": 10}),
        ("gap-wall", {"pixel_count": 10, "ip_address": "192.0.2.7"}),
    ],
)
def test_a_device_with_a_gaps_id_is_a_device(
    ledfx: MagicMock, device_id: str, config: dict[str, object]
) -> None:
    """Its pixels are checked as any device's, and it lights. Only a dummy
    called "gap-..." is taken for the frontends' placeholder."""
    device = add_device(ledfx, device_id, config)
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_segments(SIGN, [Segment(device_id, 0, 10, False)])
    assert caught.value.loc == ("body", "segments", 0, "end")

    ledfx.virtuals.set_segments(SIGN, [Segment(device_id, 0, 9, False)])
    ledfx.virtuals.set_effect(SIGN, "singleColor", cfg({}))
    assert device.is_active()


async def test_a_new_device_named_gap_gets_another_id(ledfx: MagicMock) -> None:
    """With the id "gap" it would light the gaps of every virtual."""
    ledfx.virtuals.set_segments(SIGN, [Segment("gap", 0, 9, False)])
    device = await ledfx.devices.add_new_device(
        "dummy", {"name": "Gap", "pixel_count": 10}
    )
    assert (device.id, device.name) == ("device-gap", "Gap")
    ledfx.virtuals.set_effect(VirtualIdStr("gap"), "singleColor", cfg({}))
    assert device.is_active()


@pytest.mark.parametrize("gap", ["gap", "gap-sign"])
def test_gaps_take_up_to_the_limit(ledfx: MagicMock, gap: str) -> None:
    """Where a gap starts doesn't matter: the frontends send its place in
    the matrix."""
    half = MAX_GAP_PIXELS // 2
    segments = [
        Segment(gap, 0, half - 1, False),
        Segment("strip", 0, 9, False),
        Segment(gap, half + 10, MAX_GAP_PIXELS + 9, False),
    ]
    ledfx.virtuals.set_segments(SIGN, segments)
    assert ledfx.virtuals.get_or_raise(SIGN).pixel_count == MAX_GAP_PIXELS + 10


@pytest.mark.parametrize("gap", ["gap", "gap-sign"])
def test_gaps_past_the_limit_are_refused_at_the_one_that_passes_it(
    ledfx: MagicMock, gap: str
) -> None:
    segments = [
        Segment("strip", 0, 9, False),
        Segment(gap, 0, MAX_GAP_PIXELS - 1, False),
        Segment(gap, 0, 0, False),
    ]
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_segments(SIGN, segments)
    assert caught.value.loc == ("body", "segments", 2, "end")
    assert str(MAX_GAP_PIXELS) in str(caught.value)
    assert ledfx.virtuals.get_or_raise(SIGN).segments == [["strip", 0, 9, False]]
    ledfx.config_store.request_save.assert_not_called()


def test_a_gap_that_ends_before_it_starts_is_refused(ledfx: MagicMock) -> None:
    """It would take pixels away from the virtual."""
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_segments(SIGN, [Segment("gap-sign", 9, 0, False)])
    assert caught.value.loc == ("body", "segments", 0, "start")


def test_a_stored_gap_past_the_limit_still_loads(ledfx: MagicMock) -> None:
    """The limit is for requests: a config that was accepted keeps its
    layout."""
    stored: list[list[object]] = [["gap-wall", 0, MAX_GAP_PIXELS, False]]
    assert add_virtual(ledfx, "wall", "Wall", stored).segments == stored
