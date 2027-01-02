"""The effects of LedFx that a built effect shows in its layers.

Each runs as a part of a Blender does (ledfx.effects.parts): on the light of the built
effect, in the same frame. It is known by the id of its node, and goes on while the
layers around it change.
"""

import logging
import time
import timeit
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from ledfx.configuration.models import EffectPart
from ledfx.drawing import Drawn
from ledfx.effect_builder.description import WholeEffect
from ledfx.effect_builder.frame import DARK, EffectImage, Grid, Image
from ledfx.effects import Effect
from ledfx.effects.parts import PartsLight, RunningParts

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import MatrixShape
    from ledfx.plugin_host import SoundFeed

_LOGGER = logging.getLogger(__name__)

# How much the last frame counts in the usual time of an effect.
_SHARE_OF_LAST_FRAME = 0.1


@dataclass(frozen=True)
class Wall:
    """What they are drawn for: a light, or what stands in for one."""

    light: PartsLight
    # As it hangs on the wall.
    shape: "MatrixShape"
    # How often the light is turned. A built effect draws as if it were not.
    quarter_turns: int
    # What the built effect draws on: as large as the light, or half of that.
    grid: Grid


class WholeEffects:
    """As with RunningParts, hold the lock of the built effect to change or draw them.
    Only the loop changes them."""

    def __init__(self, ledfx: "LedFxCore", owner: type[Effect]) -> None:
        self._ledfx = ledfx
        self._parts = RunningParts(owner, with_backgrounds=True)
        self._feed: SoundFeed | None = None
        # Those that another built effect runs now; None while none took over.
        self._handed_over: Collection[Effect] | None = None
        # Seconds that they took in this frame, and that this thread worked for them.
        self.taken = 0.0
        self.worked = 0.0
        # Seconds that each takes as a rule.
        self._usual: dict[str, float] = {}
        # Those that the last frame had: not one in a hidden layer.
        self._drawn: set[str] = set()

    @property
    def running(self) -> Mapping[str, Effect]:
        return self._parts.all

    @property
    def own_draws(self) -> Sequence[Drawn]:
        return self._parts.own_draws

    # ---- which ones

    def take(self, wanted: Mapping[str, WholeEffect], light: PartsLight | None) -> None:
        """Run these, by their nodes, on light if there is one. One that is there
        already goes on, with its new settings. It raises nothing: one that fails is
        black. Nothing once another built effect took over."""
        if self._handed_over is not None:
            return
        for name, effect in self._parts.all.items():
            if name not in wanted or effect.type != wanted[name].type:
                new = self._new(wanted[name]) if name in wanted else None
                self._replace(name, new)
        for name, whole in wanted.items():
            running = self._parts.all.get(name)
            if running is None:
                self._replace(name, self._new(whole))
            else:
                self._change(running, whole)
        self._usual = {name: s for name, s in self._usual.items() if name in wanted}
        if light is not None:
            self._parts.start(light)

    def _new(self, whole: WholeEffect) -> Effect | None:
        part = EffectPart(type=whole.type, config=whole.settings.as_dict())
        try:
            return self._ledfx.effects.new_part(part)
        except Exception:
            _LOGGER.exception("LedFx can't make %s for a layer", whole.type)
            return None

    def _replace(self, name: str, effect: Effect | None) -> None:
        before = self._parts.put(name, effect)
        if before is not None and before.is_active:
            self._parts.stop(name, before)

    def _change(self, running: Effect, whole: WholeEffect) -> None:
        """Nothing if it has these settings, and draws the present values of the saved
        colors in them."""
        drawn = self._ledfx.palette.drawn(whole.settings)
        if running.stored_config == whole.settings and running.config == drawn:
            return
        try:
            # Who changes the built effect tells of that, if it is on a light at all.
            running.update_config(whole.settings, is_told=False)
        except Exception:
            _LOGGER.exception("%s refused its new settings", running.name)

    # ---- on a light

    def start(self, light: PartsLight) -> None:
        self._parts.start(light)

    def stop(self) -> None:
        """Not those that another built effect runs on."""
        for name, effect in self._parts.all.items():
            if effect.is_active and effect not in (self._handed_over or ()):
                self._parts.stop(name, effect)

    def hand_over(self, successor: "WholeEffects") -> None:
        """Have successor run these on, on the same light. Until this built effect
        stops it shows them too."""
        handed_over = []
        for name, effect in self._parts.all.items():
            there = successor._parts.all.get(name)
            if there is not None and there.type == effect.type:
                successor._replace(name, effect)
                handed_over.append(effect)
        self._handed_over = handed_over

    def take_back(
        self, wanted: Mapping[str, WholeEffect], light: PartsLight | None
    ) -> None:
        """The successor didn't come to the light. Those that it stopped start anew."""
        self._handed_over = None
        self._parts.listen_to(self._feed)
        self.take(wanted, light)

    def listen_to(self, feed: "SoundFeed | None") -> None:
        """Have them hear this. None: what LedFx hears."""
        self._feed = feed
        self._parts.listen_to(feed)

    def frequency_range_changed(self) -> None:
        self._parts.frequency_range_changed()

    def set_init(self) -> None:
        self._parts.set_init()

    # ---- their pictures

    def begin_frame(self) -> None:
        self.taken = self.worked = 0.0
        self._drawn.clear()

    def draw(self, name: str, wall: Wall) -> Image:
        """The next picture of one."""
        began, worked_before = timeit.default_timer(), time.thread_time()
        shown = self._parts.picture(name, wall.shape, wall.light)
        image = DARK
        if shown is not None:
            colors = np.rot90(np.asarray(shown), -wall.quarter_turns)
            if colors.shape[:2] != (wall.grid.rows, wall.grid.columns):
                colors = colors[::2, ::2]
            shares = np.multiply(colors, np.float32(1 / 255), dtype=np.float32)
            image = EffectImage(shares)
        taken = timeit.default_timer() - began
        self.taken += taken
        self.worked += time.thread_time() - worked_before
        usual = self._usual.get(name, taken)
        self._usual[name] = usual + (taken - usual) * _SHARE_OF_LAST_FRAME
        self._drawn.add(name)
        return image

    @property
    def slowest(self) -> str | None:
        """The node of the one that takes the most time."""
        return max(self._drawn, key=self._usual.__getitem__, default=None)

    @property
    def failed(self) -> str | None:
        """The node of the first one that can't be shown."""
        return next(
            (name for name in self._parts.all if self._parts.has_failed(name)), None
        )
