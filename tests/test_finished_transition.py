"""The render thread draws the end of a transition, and the loop then stops and
unregisters the effect that faded out: the effect registry belongs to it."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.effects import Effect
from ledfx.loop_thread import on_loop_thread
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import cfg, running_core

STRIP = VirtualId("dj bird")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def set_effect(ledfx: MagicMock, effect_type: str) -> Effect:
    ledfx.virtuals.set_effect(STRIP, effect_type, cfg({}), fallback=None)
    return ledfx.virtuals.get_or_raise(STRIP).active_effect


def draw_the_transition(virtual: Virtual) -> None:
    """What the render thread does, frame by frame."""
    transition = virtual._transition
    assert transition is not None
    while not transition.is_drawn:
        with virtual.lock:
            virtual.assemble_frame()


async def test_the_effect_that_faded_out_stops_on_the_loop(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = ledfx.loop = asyncio.get_running_loop()
    old = set_effect(ledfx, "rainbow")
    stopped_on_the_loop: list[bool] = []
    stop = old.deactivate

    def note_and_stop() -> None:
        stopped_on_the_loop.append(on_loop_thread(loop))
        stop()

    monkeypatch.setattr(old, "deactivate", note_and_stop)
    new = set_effect(ledfx, "single_color")
    assert set(ledfx.effects.values()) == {old, new}

    await asyncio.to_thread(draw_the_transition, ledfx.virtuals.get_or_raise(STRIP))
    await asyncio.sleep(0)

    assert stopped_on_the_loop == [True]
    assert set(ledfx.effects.values()) == {new}


async def test_an_effect_set_before_the_old_one_is_gone_keeps_its_own_entry(
    ledfx: MagicMock,
) -> None:
    """Ids are used again once free. The old effect keeps its id until the
    loop has stopped it, so the new one of the same type gets another."""
    ledfx.loop = asyncio.get_running_loop()
    old = set_effect(ledfx, "rainbow")
    set_effect(ledfx, "single_color")
    drawing = asyncio.to_thread(draw_the_transition, ledfx.virtuals.get_or_raise(STRIP))
    await drawing
    new = set_effect(ledfx, "rainbow")

    await asyncio.sleep(0)

    assert not old.is_active
    assert new.is_active
    assert ledfx.effects.get(new.id) is new
