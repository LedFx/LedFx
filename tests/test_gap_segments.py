"""Gaps in a virtual: pixels of its effect that go to no device (the empty
cells of a matrix). A segment is a gap when its device is "gap"."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.api.virtual import VirtualEndpoint
from ledfx.beat import frames_drawn
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Segment
from ledfx.errors import Invalid, UnknownId
from ledfx.virtuals import MAX_GAP_PIXELS
from tests.test_utilities.device_core import (
    add_device,
    core_without_a_loop,
)
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    draw_segments,
)

SIGN = VirtualId("sign")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A device "strip" (50 px), and the virtual "sign" on its first 10."""
    with core_without_a_loop(monkeypatch) as core:
        add_device(core, "strip", {"pixel_count": 50})
        add_virtual(core, "sign", "Sign", [["strip", 0, 9, False]])
        yield core


@pytest.mark.parametrize("at_once", [False, True])
def test_a_gap_takes_pixels_and_lights_nothing(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, at_once: bool
) -> None:
    draw_segments(monkeypatch, at_once=at_once)
    ledfx.virtuals.set_segments(
        SIGN,
        [
            Segment("strip", 0, 4, False),
            Segment("gap", 5, 14, False),
            Segment("strip", 5, 9, True),
        ],
    )
    ledfx.virtuals.set_effect(SIGN, "single_color", cfg({}))
    sign = ledfx.virtuals.get_or_raise(SIGN)
    assert sign.pixel_count == 20

    each_pixel_its_index = np.repeat(np.arange(20.0)[:, np.newaxis], 3, axis=1)
    sign.flush(each_pixel_its_index)

    strip = ledfx.devices.get("strip")
    on_the_strip = strip.assemble_frame()[:10, 0]
    assert list(on_the_strip) == [0, 1, 2, 3, 4, 19, 18, 17, 16, 15]
    assert sign.refresh_rate == frames_drawn(strip.max_refresh_rate)


def test_no_other_id_is_a_gap(ledfx: MagicMock) -> None:
    with pytest.raises(UnknownId) as caught:
        ledfx.virtuals.set_segments(SIGN, [Segment("gap-sign", 0, 9, False)])
    assert (caught.value.kind, caught.value.id) == ("device", "gap-sign")


@pytest.mark.parametrize("sent", ["gap-sign", "gap-other", "gap-"])
async def test_v1_takes_an_old_gap(ledfx: MagicMock, sent: str) -> None:
    """Clients up to 2.2.0 send "gap-<virtual id>". It is stored as every gap."""
    body = {"segments": [["strip", 0, 4, False], [sent, 5, 9, False]]}
    endpoint = VirtualEndpoint(ledfx)
    _, reply = await call_v1(endpoint, "POST", body, virtual_id=SIGN)
    segments = [["strip", 0, 4, False], ["gap", 5, 9, False]]
    assert reply == {"status": "success", "segments": segments}
    entry = ledfx.virtuals.get_or_raise(SIGN).entry
    assert [list(segment) for segment in entry.segments] == segments


async def test_a_device_named_gap_is_a_device(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_segments(SIGN, [Segment("gap", 0, 9, False)])
    device = await ledfx.devices.add_new_device(
        "dummy", {"name": "Gap", "pixel_count": 10}
    )
    own_virtual = ledfx.virtuals.own_virtual(device.id)
    ledfx.virtuals.set_effect(own_virtual.id, "single_color", cfg({}))
    assert device.is_active()


def test_gaps_take_up_to_the_limit(ledfx: MagicMock) -> None:
    """Where a gap starts doesn't matter: the frontends send its place in
    the matrix."""
    half = MAX_GAP_PIXELS // 2
    segments = [
        Segment("gap", 0, half - 1, False),
        Segment("strip", 0, 9, False),
        Segment("gap", half + 10, MAX_GAP_PIXELS + 9, False),
    ]
    ledfx.virtuals.set_segments(SIGN, segments)
    assert ledfx.virtuals.get_or_raise(SIGN).pixel_count == MAX_GAP_PIXELS + 10


def test_gaps_past_the_limit_are_refused_at_the_one_that_passes_it(
    ledfx: MagicMock,
) -> None:
    segments = [
        Segment("strip", 0, 9, False),
        Segment("gap", 0, MAX_GAP_PIXELS - 1, False),
        Segment("gap", 0, 0, False),
    ]
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_segments(SIGN, segments)
    assert caught.value.loc == ("body", "segments", 2, "end")
    message = caught.value.message
    assert message is not None
    assert (message.key, message.values) == (
        "light_gaps_too_long",
        {"most": MAX_GAP_PIXELS},
    )
    assert ledfx.virtuals.get_or_raise(SIGN).segments == [["strip", 0, 9, False]]
    ledfx.config_store.request_save.assert_not_called()


def test_a_gap_that_ends_before_it_starts_is_refused(ledfx: MagicMock) -> None:
    """It would take pixels away from the virtual."""
    with pytest.raises(Invalid) as caught:
        ledfx.virtuals.set_segments(SIGN, [Segment("gap", 9, 0, False)])
    assert caught.value.loc == ("body", "segments", 0, "start")


def test_a_stored_gap_past_the_limit_still_loads(ledfx: MagicMock) -> None:
    """The limit is for requests: a config that was accepted keeps its
    layout."""
    stored: list[list[object]] = [["gap", 0, MAX_GAP_PIXELS, False]]
    assert add_virtual(ledfx, "wall", "Wall", stored).segments == stored
