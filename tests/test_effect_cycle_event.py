"""An effect reports a finished cycle as an event, delivered on the loop."""

import threading
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.events import EffectCycleCompleteEvent, Event, Events
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualIdStr("matrix")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def test_texter2d_reports_its_text_scrolling_past(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.set_effect(MATRIX, "texter2d", cfg({"text": "hi"}))
    texter = virtual.active_effect
    texter._render()  # the first frame lays the text out
    last_word = texter.sentence.wordblocks[-1]
    last_word.pose.x = -100  # scrolled off the left edge
    ledfx.events.fire_event.reset_mock()

    texter.side_scroll_func()

    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    # The name WebSocket clients subscribe to.
    cycles = [event for event in fired if event.event_type == "effect_cycle_complete"]
    assert [event.to_dict() for event in cycles] == [
        {
            "event_type": "effect_cycle_complete",
            "virtual_id": "matrix",
            "effect_id": texter.id,
            "effect_instance": texter.instance_number,
        }
    ]


def test_the_cycle_event_reaches_its_listeners_on_the_loop() -> None:
    received_on: list[int | None] = []
    received = threading.Event()

    def listener(event: EffectCycleCompleteEvent) -> None:
        received_on.append(threading.get_ident())
        received.set()

    with loop_running_in_another_thread() as running:
        core = MagicMock()
        core.loop = running.loop
        events = Events(core)
        events.add_listener(listener, Event.EFFECT_CYCLE_COMPLETE)
        # Fired here, as a render thread fires it.
        events.fire_event(
            EffectCycleCompleteEvent(VirtualIdStr("matrix"), "texter2d", 1)
        )
        assert received.wait(timeout=5)
        loop_thread = running.thread.ident
    assert received_on == [loop_thread]
