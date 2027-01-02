"""One version of a built effect: a description with the colors it uses, and
trying it out before a light shows it."""

import logging
import sys
import time
import timeit
from collections.abc import Mapping

import numpy as np

from ledfx.effect_builder.cost import estimate_cost
from ledfx.effect_builder.description import Description, palette_ids
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import EffectImage, Grid, Image
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.program import (
    Memory,
    Program,
    compile_program,
)
from ledfx.palette import Palette

_LOGGER = logging.getLogger(__name__)

_WHITE = "#ffffff"


class Version:
    """A description with its colors, compiled for the light it is on. Used by
    one thread at a time: whoever tries it out, and then the effect that shows
    it."""

    def __init__(self, description: Description, palette: Mapping[str, str]) -> None:
        self.description = description
        self._palette = palette
        # As it was drawn last.
        self.program: Program | None = None

    @property
    def has_whole_effects(self) -> bool:
        return bool(self.description.whole_effects)

    def has_colors_of(self, other: "Version") -> bool:
        return self._palette == other._palette

    def on(self, grid: Grid) -> Program:
        if self.program is None or self.program.grid != grid:
            self.program = compile_program(self.description, grid, self._palette)
        return self.program


def version_of(description: Description, palette: Palette) -> Version:
    """description with the present values of the palette ids in it. White stands
    in for one that is gone."""
    values: dict[str, str] = {}
    for entry_id in sorted(palette_ids(description)):
        value = palette.value_of(entry_id)
        if value is None:
            _LOGGER.warning("A built effect uses %s, which is gone", entry_id)
        values[entry_id] = value or _WHITE
    return Version(description, values)


class TooHeavy(Exception):
    """An effect that would take too long on its light, however it is drawn."""

    def __init__(self, dearest_node: str | None) -> None:
        super().__init__("This effect takes too long to draw on this light")
        self.dearest_node = dearest_node


_TRIAL_STEP_S = 1 / 60
# The first makes the tables of colors, and any can be held up by something else.
_TRIAL_FRAMES = 5
# How far time.thread_time goes on at once. Python says 100 ns on Windows too, but
# there it counts the ticks of the system.
_THREAD_CLOCK_STEP_S = 1 / 64 if sys.platform == "win32" else 0.0


def try_out(
    version: Version, grid: Grid, budget: float, memory: Memory, signals: Signals
) -> Pace:
    """Draw version on grid without showing it, and return the pace at which its
    frames stay within budget (seconds). memory is used up: give a copy. Takes a
    while, so not on the event loop.

    Raises NodeFailed if it can't be drawn, and TooHeavy if it takes too long at
    half the size too.

    Its effects of LedFx are not drawn, and black here. They run only on the light, and
    however long they take, they are never too much for it: see PaceKeeper."""
    for pace, tried in ((Pace.FULL, grid), (Pace.HALF_SIZE, grid.halved())):
        if _stays_within(budget, version.on(tried), memory, signals):
            return pace
    raise TooHeavy(estimate_cost(version.on(grid)).dearest_node)


def _stays_within(
    budget: float, program: Program, memory: Memory, signals: Signals
) -> bool:
    """Whether a frame of program takes budget seconds at most.

    One that does by the wall clock is enough. On a busy computer that clock counts
    other threads too, so else the work of this thread alone counts, in all frames
    after the first. Its clock may have been just before its next step."""
    black = EffectImage(
        np.zeros((program.grid.rows, program.grid.columns, 3), np.float32)
    )

    def draw_black(_node_id: str) -> Image:
        return black

    worked_before = 0.0
    for number in range(_TRIAL_FRAMES):
        if number == 1:
            worked_before = time.thread_time()
        began = timeit.default_timer()
        program.draw(memory, _TRIAL_STEP_S, signals, draw_black)
        if timeit.default_timer() - began <= budget:
            return True
    worked = time.thread_time() - worked_before + _THREAD_CLOCK_STEP_S
    return worked <= budget * (_TRIAL_FRAMES - 1)
