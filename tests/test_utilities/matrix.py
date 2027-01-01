"""A matrix effect, running on a virtual with rows, fed and drawn by hand."""

import timeit
from collections.abc import Callable, Iterator
from typing import TypeVar
from unittest.mock import MagicMock, patch

import numpy as np

from ledfx.configuration.models import VirtualConfig
from ledfx.devices import MatrixShape
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.melbank import FrequencyRange
from ledfx.effects.twod import Twod
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source

MatrixEffect = TypeVar("MatrixEffect", bound=Twod)


class MatrixVirtual:
    """What a matrix effect reads from the virtual it runs on."""

    def __init__(self, rows: int, columns: int) -> None:
        self.id = "matrix"
        self.name = "matrix"
        self.is_device = False
        self.refresh_rate = 62
        self.frame_at: float | None = None  # a test draws it when it likes
        self.config = VirtualConfig.model_validate({"name": "matrix", "rows": rows})
        self.frequency_range = FrequencyRange(20, 15000)
        self.pixel_count = self.effective_pixel_count = rows * columns

    @property
    def shape(self) -> MatrixShape:
        rows = self.config.rows
        return MatrixShape(rows, self.pixel_count // rows)


def matrix_of(effect: Twod) -> MatrixVirtual:
    """The stand-in for a virtual that effect runs on."""
    virtual: object = effect._virtual
    assert isinstance(virtual, MatrixVirtual)
    return virtual


class MatrixEffects:
    """Starts matrix effects, and stops them at the end of the test."""

    def __init__(self) -> None:
        self._started: list[Twod] = []

    def start(
        self,
        effect_class: Callable[[MagicMock, dict[str, object]], MatrixEffect],
        rows: int,
        columns: int,
        **settings: object,
    ) -> MatrixEffect:
        core = fake_ledfx()
        # A stand-in source: audio effects must not open a real stream.
        give_audio_source(core, MagicMock(spec=AudioAnalysisSource))
        effect = effect_class(core, settings)
        effect.activate(MatrixVirtual(rows, columns))
        self._started.append(effect)
        return effect

    def stop(self) -> None:
        for effect in self._started:
            effect._deactivate()


def matrix_effects() -> Iterator[MatrixEffects]:
    """Fixture body: use as ``yield from matrix_effects()``."""
    effects = MatrixEffects()
    yield effects
    effects.stop()


def drawn(effect: Twod) -> np.ndarray:
    """The next frame, as rows x columns x RGB."""
    effect._render()
    assert effect.pixels is not None
    return effect.pixels.reshape(effect.t_height, effect.t_width, 3).copy()


def frame_after(effect: Twod, seconds: float) -> np.ndarray:
    """The next frame, drawn exactly this long after the one before. The computer's
    own clock would put what moves somewhere else in each run."""
    effect._last_frame_time = 0.0
    with patch.object(timeit, "default_timer", lambda: seconds):
        return drawn(effect)
