"""The render thread draws a frame under Virtual.lock. The loop takes the same
lock to change what a frame is drawn from, or to draw one itself."""

import threading
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import cfg, running_core


@pytest.fixture
def strip(monkeypatch: pytest.MonkeyPatch) -> Iterator[Virtual]:
    """A virtual of 50 pixels that runs an effect; the tests draw its frames."""
    core = running_core(monkeypatch)
    ledfx: MagicMock = next(core)
    strip_id = VirtualIdStr("dj bird")
    ledfx.virtuals.set_effect(strip_id, "single_color", cfg({}), fallback=None)
    yield ledfx.virtuals.get_or_raise(strip_id)
    next(core, None)


def draw_a_frame(virtual: Virtual) -> None:
    with virtual.lock:
        virtual.flush(virtual.assemble_frame())


def test_a_frame_sees_all_of_a_config_change_or_none(
    strip: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A frame due halfway used to keep the old grouping for good: it worked
    the sizes out again before the new config was there."""
    frames: list[threading.Thread] = []
    clear_sizes = strip.invalidate_cached_props

    def clear_sizes_with_a_frame_due() -> None:
        clear_sizes()
        frame = threading.Thread(target=draw_a_frame, args=[strip])
        frames.append(frame)
        frame.start()
        frame.join(timeout=0.3)

    monkeypatch.setattr(strip, "invalidate_cached_props", clear_sizes_with_a_frame_due)

    strip.replace_config(strip.config.model_copy(update={"grouping": 5}))

    for frame in frames:
        frame.join(timeout=5)
    assert frames
    assert strip.effective_pixel_count == 10
    effect = strip.active_effect
    assert effect is not None
    assert len(effect.pixels) == 10


def test_a_config_change_waits_for_the_frame_being_drawn(strip: Virtual) -> None:
    new = strip.config.model_copy(update={"grouping": 5})
    changing = threading.Thread(target=strip.replace_config, args=[new])

    with strip.lock:  # the render thread draws
        changing.start()
        changing.join(timeout=0.3)
        grouping_during_the_frame = strip.config.grouping
    changing.join(timeout=5)

    assert grouping_during_the_frame == 1
    assert strip.config.grouping == 5


def test_the_sizes_are_cleared_once_the_new_config_is_in_place(
    strip: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever reads a size next works it out from the config, and keeps it."""
    groupings: list[int] = []
    monkeypatch.setattr(
        strip,
        "invalidate_cached_props",
        lambda: groupings.append(strip.config.grouping),
    )

    strip.replace_config(strip.config.model_copy(update={"grouping": 5}))

    assert groupings == [5]


def test_a_forced_colour_waits_for_the_frame_being_drawn(
    strip: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[np.ndarray] = []
    monkeypatch.setattr(strip, "flush", sent.append)
    forcing = threading.Thread(target=strip.force_frame, args=[(1, 2, 3)])

    with strip.lock:  # the render thread draws
        forcing.start()
        forcing.join(timeout=0.3)
        sent_during_the_frame = len(sent)
    forcing.join(timeout=5)

    assert sent_during_the_frame == 0
    assert [frame[0].tolist() for frame in sent] == [[1, 2, 3]]
