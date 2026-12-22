"""A virtual with many short segments sends the pixels of a device at once,
through index arrays. LedFx chooses that way itself, and the lights and the
preview show the same either way."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import Segment, VirtualConfig
from ledfx.devices import DeviceManager
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.virtuals import (
    AT_ONCE_BELOW_PIXELS_A_SEGMENT,
    AT_ONCE_FROM_SEGMENTS,
    Virtual,
)
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    draw_segments,
    install_virtuals,
    no_render,
    stop_virtuals,
)

SIGN = VirtualIdStr("sign")
DEVICE_PIXELS = 4096


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The devices "left" and "right", and the virtual "sign"."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = install_virtuals(fake_ledfx())
    core.devices = DeviceManager(core, context_of_core(core))
    for device_id in ("left", "right"):
        core.devices.create(
            id=DeviceIdStr(device_id),
            type="dummy",
            config={"name": device_id, "pixel_count": DEVICE_PIXELS},
            context=context_of_core(core),
        )
    add_virtual(
        core,
        SIGN,
        "Sign",
        [["left", 0, 9, False]],
        effect={"type": "single_color", "config": {}},
    )
    yield core
    stop_virtuals(core)


def scattered(seed: int, count: int = 40) -> list[Segment]:
    """Short segments in a random order on both devices, some reversed, with
    gaps between them."""
    rng = np.random.default_rng(seed)
    places = rng.permutation(2 * count)
    segments = []
    for place in places[:count]:
        device = "left" if place % 2 else "right"
        start = int(place) * 12
        end = start + int(rng.integers(0, 12))
        segments.append(Segment(device, start, end, bool(rng.integers(2))))
        if rng.integers(4) == 0:
            segments.append(Segment("gap", 0, int(rng.integers(0, 5)), False))
    return segments


def drawn(
    ledfx: MagicMock, segments: list[Segment], grouping: int, flash: bool
) -> list[NDArray[np.float64]]:
    """What the two devices and the preview show after one frame."""
    ledfx.virtuals.set_segments(SIGN, segments)
    ledfx.virtuals.set_config(SIGN, VirtualConfig(name="Sign", grouping=grouping))
    sign = ledfx.virtuals.get_or_raise(SIGN)
    sign.oneshots.clear()
    if flash:
        # At its full strength for the whole test: half over the picture.
        sign.add_oneshot(Flash([0, 0, 255], 0, 60_000, 0, 1))
        sign.oneshots[0].update = lambda: None
        sign.oneshots[0]._weight = 0.5
    size = (sign.effective_pixel_count, 3)
    sign.assembled_frame = np.random.default_rng(1).uniform(0, 255, size)
    sign.flush()
    devices = [ledfx.devices.get(device_id) for device_id in ("left", "right")]
    frames = [device.assemble_frame().copy() for device in devices]
    return [*frames, sign.assembled_frame.copy()]


@pytest.mark.parametrize("flash", [False, True])
@pytest.mark.parametrize("grouping", [1, 3])
@pytest.mark.parametrize("seed", range(5))
def test_both_ways_show_the_same(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    seed: int,
    grouping: int,
    flash: bool,
) -> None:
    sign = ledfx.virtuals.get_or_raise(SIGN)
    segments = scattered(seed)
    draw_segments(monkeypatch, at_once=False)
    by_segment = drawn(ledfx, segments, grouping, flash)
    assert not sign._device_remap

    draw_segments(monkeypatch, at_once=True)
    ledfx.virtuals.set_segments(SIGN, [Segment("left", 0, 9, False)])
    at_once = drawn(ledfx, segments, grouping, flash)
    assert sign._device_remap

    for one, other in zip(by_segment, at_once, strict=True):
        np.testing.assert_array_equal(one, other)


@pytest.mark.parametrize(
    ("count", "pixels", "at_once"),
    [
        (AT_ONCE_FROM_SEGMENTS, 1, True),
        (AT_ONCE_FROM_SEGMENTS, AT_ONCE_BELOW_PIXELS_A_SEGMENT - 1, True),
        # Long segments go one by one, however many there are.
        (AT_ONCE_FROM_SEGMENTS, AT_ONCE_BELOW_PIXELS_A_SEGMENT, False),
        (100, AT_ONCE_BELOW_PIXELS_A_SEGMENT, False),
        # And so do a few.
        (AT_ONCE_FROM_SEGMENTS - 1, 1, False),
    ],
)
@pytest.mark.parametrize("complex_segments", [False, True])
def test_ledfx_chooses_by_the_segments(
    ledfx: MagicMock, count: int, pixels: int, at_once: bool, complex_segments: bool
) -> None:
    """Gaps don't count, and v1's setting changes nothing."""
    config = VirtualConfig(name="Sign", complex_segments=complex_segments)
    ledfx.virtuals.set_config(SIGN, config)
    segments = [
        Segment("left", n * pixels, (n + 1) * pixels - 1, False) for n in range(count)
    ]
    ledfx.virtuals.set_segments(SIGN, [*segments, Segment("gap", 0, 4000, False)])

    sign = ledfx.virtuals.get_or_raise(SIGN)
    assert bool(sign._device_remap) is at_once
    assert sign.config.complex_segments is complex_segments


def test_a_copied_effect_goes_segment_by_segment(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_segments(SIGN, scattered(1))
    sign = ledfx.virtuals.get_or_raise(SIGN)
    assert sign._device_remap

    ledfx.virtuals.set_config(SIGN, VirtualConfig(name="Sign", mapping="copy"))
    assert not sign._device_remap
    ledfx.virtuals.set_config(SIGN, VirtualConfig(name="Sign", mapping="span"))
    assert sign._device_remap


def test_a_calibration_shows_its_pattern_on_many_short_segments(
    ledfx: MagicMock,
) -> None:
    segments = [Segment("left", 2 * n, 2 * n + 1, False) for n in range(20)]
    ledfx.virtuals.set_segments(SIGN, segments)
    sign = ledfx.virtuals.get_or_raise(SIGN)
    assert sign._device_remap

    ledfx.virtuals.set_calibration(SIGN, True)
    sign.flush(np.zeros((sign.effective_pixel_count, 3)))

    shown = ledfx.devices.get("left").assemble_frame()
    assert all(shown[segment.start : segment.end + 1].any() for segment in segments)
