"""Virtual.deactivate waits for a frame that is drawn at that moment only so
long (#2031).

A frame stuck in a flush (a device that never answers) must not hold the
loop, and with it shutdown, for ever.
"""

import logging
import threading
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    stop_virtuals,
)


class StuckRender:
    """Stands in for Virtual.draw_frame: a frame that never finishes,
    as a flush to a device that does not answer, until released."""

    def __init__(self) -> None:
        self.began = threading.Event()
        self.released = threading.Event()

    def render(self) -> None:
        self.began.set()
        self.released.wait(timeout=30)


@pytest.fixture
def stuck_render(monkeypatch: pytest.MonkeyPatch) -> Iterator[StuckRender]:
    stuck = StuckRender()
    monkeypatch.setattr(Virtual, "draw_frame", stuck.render)
    yield stuck
    stuck.released.set()


@pytest.fixture
def core(stuck_render: StuckRender) -> Iterator[MagicMock]:
    ledfx = install_virtuals(fake_ledfx())
    yield ledfx
    stop_virtuals(ledfx)


def test_deactivate_gives_up_on_a_stuck_frame(
    core: MagicMock, stuck_render: StuckRender, caplog: pytest.LogCaptureFixture
) -> None:
    virtual = add_virtual(
        core,
        "strip",
        "strip",
        [["strip", 0, 49, False]],
        effect={"type": "rainbow", "config": {}},
    )
    assert virtual.active
    assert stuck_render.began.wait(timeout=10)

    caller = threading.Thread(target=virtual.deactivate, daemon=True)
    with caplog.at_level(logging.WARNING, logger="ledfx.virtuals"):
        caller.start()
        caller.join(timeout=5)

    assert not caller.is_alive(), "deactivate is still waiting for the frame"
    assert not virtual.active
    assert len(logged(caplog, "ledfx.virtuals")) == 1
