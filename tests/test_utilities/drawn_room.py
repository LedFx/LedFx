"""Lights whose frames a test draws one by one, and looks at every one of them."""

from collections.abc import Iterator, Mapping
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualId
from ledfx.drawing import Drawing
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import Virtual
from tests.test_utilities.device_core import add_device, real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    stop_virtuals,
)

STRIP = VirtualId("strip")
RED: Mapping[str, object] = {"type": "single_color", "config": {"color": "#ff0000"}}

Frame = NDArray[np.float64]


class DrawnRoom:
    """Lights on dummy devices, drawn a frame at a time by a clock that only draw
    moves. What reaches each device is in sent."""

    def __init__(self, core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.core = core
        core.loop = self.loop = FakeLoop()
        core.drawing = MagicMock(spec=Drawing)
        core.drawing.has_run_for.return_value = 0.0
        core.drawing.sooner_by.return_value = 0.0
        core.drawing.remove_all.return_value = list[object]()
        clock = SimpleNamespace(
            monotonic=self.loop.time, perf_counter=self.loop.time, time=self.loop.time
        )
        monkeypatch.setattr("ledfx.virtuals.time", clock)
        self.sent: dict[str, list[Frame]] = {}

    def add_device(self, device_id: str, pixels: int = 4) -> None:
        device = add_device(self.core, device_id, {"pixel_count": pixels})
        frames = self.sent[device_id] = list[Frame]()

        def record(data: NDArray[np.generic]) -> None:
            frames.append(data.astype(np.float64))

        self._monkeypatch.setattr(device, "flush", record)

    def add_light(
        self,
        light: str,
        *segments: list[object],
        effect: Mapping[str, object] | None = RED,
    ) -> Virtual:
        return add_virtual(self.core, light, light, list(segments), effect=effect)

    def draw(self, seconds: float, *, fps: float = 60) -> None:
        """Let this much time pass, with a frame of each light that runs, fps times
        a second."""
        for _ in range(round(seconds * fps)):
            self.loop.advance(1 / fps)
            for light in list(self.core.virtuals.values()):
                for effect in light.shown_effects():
                    if isinstance(effect, TemporalEffect):
                        effect.step()
                light.draw_frame()
            self.loop.run_ready()

    def take_frames(self, device_id: str = "lamp") -> list[Frame]:
        """The frames that were sent since the last time."""
        frames = list(self.sent[device_id])
        self.sent[device_id].clear()
        return frames


def drawn_room(
    monkeypatch: pytest.MonkeyPatch,
    settings: dict[str, object] | None = None,
    *,
    pixels: int = 4,
) -> Iterator[DrawnRoom]:
    """Fixture body: a room with one red light, STRIP, which is all of the device
    "lamp". Use as ``yield from drawn_room(monkeypatch)``."""
    core = install_virtuals(fake_ledfx(settings))
    room = DrawnRoom(core, monkeypatch)
    real_devices(core)
    room.add_device("lamp", pixels)
    room.add_light(STRIP, ["lamp", 0, pixels - 1, False])
    room.draw(0.5)
    assert room.take_frames()[-1][:, 0].min() == 255
    yield room
    stop_virtuals(core)
