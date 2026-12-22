"""Spectrum: who gets it, and how often."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx import spectrum as spectrum_module
from ledfx.configuration.models import LedFxConfig
from ledfx.spectrum import Spectrum

FREQUENCIES = np.array([20, 400])


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def make_spectrum() -> Spectrum:
    return Spectrum(
        SimpleNamespace(loop=asyncio.get_running_loop(), config=LedFxConfig())
    )


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(spectrum_module, "clock", clock)
    return clock


def ignore(levels: NDArray[np.floating], frequencies: NDArray[np.integer]) -> None:
    pass


@pytest.mark.parametrize("fps", [1, 10, 25, 30, 45, 60, 120])
async def test_a_watcher_gets_the_rate_it_asked_for(clock: Clock, fps: int) -> None:
    spectrum = make_spectrum()
    spectrum.watch(fps, ignore)
    frames = 0
    for block in range(600):  # ten seconds of sound, not quite evenly
        clock.now = 100 + block / 60 + (block % 3) * 0.001
        frames += len(spectrum.take_due())
    assert frames == pytest.approx(10 * min(fps, 60), abs=1)


async def test_a_silence_is_not_caught_up_on(clock: Clock) -> None:
    spectrum = make_spectrum()
    spectrum.watch(10, ignore)
    assert len(spectrum.take_due()) == 1
    clock.now += 60
    due = []
    for _ in range(6):  # a tenth of a second
        due.append(len(spectrum.take_due()))
        clock.now += 1 / 60
    assert due == [1, 0, 0, 0, 0, 1]


async def test_each_watcher_has_its_own_rate_and_gets_a_copy(clock: Clock) -> None:
    spectrum = make_spectrum()
    heard: list[tuple[str, list[float]]] = []
    spectrum.watch(60, lambda levels, _: heard.append(("fast", levels.tolist())))
    spectrum.watch(1, lambda levels, _: heard.append(("slow", levels.tolist())))
    levels = np.array([0.0, 1.0])
    for _ in range(2):
        spectrum.send(spectrum.take_due(), levels, FREQUENCIES)
        levels += 1  # the melbanks write each block to the same array
        clock.now += 1 / 60
    await asyncio.sleep(0)
    assert heard == [("fast", [0, 1]), ("slow", [0, 1]), ("fast", [1, 2])]


async def test_who_stopped_gets_no_frame_that_was_on_its_way() -> None:
    spectrum = make_spectrum()
    heard: list[object] = []
    stop = spectrum.watch(60, lambda levels, _: heard.append(levels))
    spectrum.send(spectrum.take_due(), np.zeros(2), FREQUENCIES)
    stop()
    stop()
    await asyncio.sleep(0)
    assert heard == []
    assert spectrum.take_due() == []
