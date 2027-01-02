"""The effect that runs what people build.

It never raises while it draws: an error must not stop a light. A new version
that fails gives way to the one before in the same frame.
"""

import logging
import time
import timeit
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Protocol

import numpy as np
from typing_extensions import override

from ledfx.configuration.models import VirtualConfig
from ledfx.drawing import Drawn
from ledfx.effect_builder.cost import estimate_cost
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats, Grid
from ledfx.effect_builder.listen import Listener
from ledfx.effect_builder.pace import Pace, PaceKeeper
from ledfx.effect_builder.pictures import Pictures, without_missing
from ledfx.effect_builder.program import Memory, NodeFailed, picture_srcs
from ledfx.effect_builder.sources import SourceName
from ledfx.effect_builder.version import Version, try_out
from ledfx.effect_builder.whole_effects import Wall, WholeEffects
from ledfx.effects import LONGEST_STEP_SECONDS, Effect, keeps_its_colors
from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect
from ledfx.effects.gradient import LOWS_VALID_SECONDS
from ledfx.effects.melbank import FrequencyRange
from ledfx.loop_thread import call_on_loop, start_on_loop
from ledfx.messages import Message, Told

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import MatrixShape

_LOGGER = logging.getLogger(__name__)

# The rest is for the other lights, and for sending the frame.
_SHARE_OF_FRAME_TIME = 0.25
# With effects of LedFx in it. By itself each of them may take as long as it wants.
_SHARE_WITH_WHOLE_EFFECTS = 0.5
# For a light that says none.
_USUAL_REFRESH_RATE = 60
# An effect that fails forgets everything and starts again, at most this often.
# In between the light is dark, and not a flicker of new starts.
_START_AFRESH_AFTER_S = 10.0
# A version that has drawn this long works. If a frame fails after that, it starts
# afresh, and only if that fails too is it given up for the one before.
_WORKS_AFTER_S = 10.0

_NO_SPECTRUM: Floats = np.zeros(0, np.float32)
SILENCE = Signals({}, {}, _NO_SPECTRUM)


@dataclass(frozen=True)
class Failure:
    """What went wrong."""

    # The node that could not be drawn. None: it was not a single node.
    node_id: str | None
    error: Told


_NOT_DRAWN = Message(
    "effect_not_drawn", "LedFx could not draw this effect. See the log for details."
)
_PART_NOT_DRAWN = Message(
    "effect_part_not_drawn",
    "LedFx could not draw this part of the effect. See the log for details.",
)


class Canvas(Protocol):
    """What an effect asks of the light that it is drawn on."""

    @property
    def log_name(self) -> str: ...

    @property
    def config(self) -> VirtualConfig: ...

    @property
    def effective_pixel_count(self) -> int: ...

    @property
    def shape(self) -> "MatrixShape": ...

    @property
    def refresh_rate(self) -> int: ...

    @property
    def frequency_range(self) -> FrequencyRange: ...


def grid_of(canvas: Canvas) -> Grid:
    """What an effect draws on for canvas: as it hangs on the wall, with the
    quarter turns of the light taken back."""
    shape = canvas.shape
    if _quarter_turns(canvas) % 2:
        return Grid(shape.columns, shape.rows)
    return Grid(shape.rows, shape.columns)


def budget_of(canvas: Canvas, *, has_whole_effects: bool = False) -> float:
    """How many seconds a frame of a built effect may take on canvas."""
    share = _SHARE_WITH_WHOLE_EFFECTS if has_whole_effects else _SHARE_OF_FRAME_TIME
    return share / (canvas.refresh_rate or _USUAL_REFRESH_RATE)


def _quarter_turns(canvas: Canvas) -> int:
    # A strip has one direction only.
    return canvas.config.rotate if canvas.config.rows > 1 else 0


@Effect.no_registration
class BuiltEffect(AudioReactiveEffect):
    """Runs one Version, and can go over to another while it runs."""

    NAME = "Built effect"
    CATEGORY = "Built"
    CHANGES_COLORS_ITSELF = True

    def __init__(
        self, ledfx: "LedFxCore", config: Mapping[str, object], version: Version
    ) -> None:
        # All of these are used with self.lock held.
        self._running = version
        # Since when it draws. None: it hasn't drawn its last frame.
        self._works_since: float | None = None
        # What to go back to if it fails, with its pace.
        self._before: tuple[Version, Pace] | None = None
        self._memory = Memory()
        self._pace = PaceKeeper()
        self._failure: Failure | None = None
        self._started_afresh_at = float("-inf")
        self._dark = False
        # The src of each picture that is being read for it.
        self._reading: frozenset[str] = frozenset()
        # Seconds since the last frame that was drawn.
        self._undrawn_s = 0.0
        self.left_out_a_frame = False
        self._listener = Listener()
        self._signals = SILENCE
        self._heard_at = float("-inf")
        # When each hit came last.
        self._hit_at: dict[SourceName, float] = {}
        self._whole_effects = WholeEffects(ledfx, type(self))
        # What takes the most time while the pace isn't the full one.
        self._slowest_node: str | None = None
        # Whether another node may take the most time since a change.
        self._find_slowest_anew = False
        super().__init__(ledfx, config)
        # Not those of version: the settings of a saved effect may have put another there.
        self._whole_effects.take(self._running.description.whole_effects, None)

    # ---- for whoever shows it on a light

    @override
    def activate(self, channel: Canvas) -> None:
        with self.lock:
            # Its pixels are new, and black: the next frame is one that it draws.
            self.left_out_a_frame = True
            # And how long it took on another light, or size, says nothing here.
            self._pace = PaceKeeper(self._pace.pace)
        super().activate(channel)
        with self.lock:
            self._whole_effects.start(channel)

    @override
    def deactivate(self) -> None:
        self._whole_effects.stop()
        super().deactivate()

    @property
    @override
    def own_draws(self) -> Sequence[Drawn]:
        return self._whole_effects.own_draws

    @override
    def frequency_range_changed(self) -> None:
        super().frequency_range_changed()
        self._whole_effects.frequency_range_changed()

    @override
    def joins_change_of_all(self, setting: str, *, automatic: bool) -> bool:
        """A dial of an effect in a layer does as that effect would by itself. One of a
        mask doesn't, as in a Blender: nobody sees its colors."""
        if not super().joins_change_of_all(setting, automatic=automatic):
            return False
        description = self._running.description
        node = description.node_of_dial(setting)
        if node is None:
            return True
        if node.id not in description.nodes_in_sight:
            return False
        keeps = node.effect is not None and keeps_its_colors(node.effect.settings)
        return not (automatic and keeps)

    def set_init(self) -> None:
        """The light has other rows, or is turned another way. It calls this between
        two frames."""
        self._whole_effects.set_init()

    @property
    def whole_effects(self) -> Mapping[str, Effect]:
        """The effects of LedFx that run in its layers, by their nodes."""
        return self._whole_effects.running

    @property
    def running(self) -> Version:
        """The version that is drawn: the one before, if the last one failed."""
        return self._running

    @property
    def failure(self) -> Failure | None:
        """What went wrong first with the version that was asked for last. The
        effect may run again: see running and is_dark."""
        return self._failure

    @property
    def is_dark(self) -> bool:
        """Whether it can't draw anything at the moment."""
        return self._dark

    @property
    def pace(self) -> Pace:
        return self._pace.pace

    @property
    def too_slow(self) -> bool:
        """Whether it takes too long, even drawn with the least work."""
        return self._pace.too_slow

    @property
    def slowest_node(self) -> str | None:
        """What takes the most time, while the effect is slowed down."""
        return self._slowest_node

    def try_out(self, version: Version, pictures: Pictures | None = None) -> Pace:
        """version.try_out on the light this effect is on, from where it is now, with
        pictures in place of its own. Takes a while, so not on the event loop."""
        with self.lock:
            virtual = self._virtual
            if virtual is None:
                raise RuntimeError("This effect is not on a light")
            grid = grid_of(virtual)
            budget = budget_of(virtual, has_whole_effects=version.has_whole_effects)
            memory, signals = self._memory.copy(), self._signals
        if pictures is not None:
            memory.pictures = pictures
        return try_out(version, grid, budget, memory, signals)

    def show(self, version: Version, pace: Pace | None = None) -> None:
        """Go over to version with the next frame, at the pace that try_out found
        for it, else at the present one. The time goes on, and so does every node
        that is still there."""
        with self.lock:
            self.go_over_to(version, pace)

    def go_over_to(self, version: Version, pace: Pace | None = None) -> None:
        """show, for a caller that holds self.lock."""
        if self._works_since is not None:
            self._before = self._running, self._pace.pace
        self._running = version
        self._works_since = None
        # A trial doesn't draw effects of LedFx: with them it can't tell that a better
        # pace fits now.
        if pace is not None and (pace >= self.pace or not version.has_whole_effects):
            self._pace = PaceKeeper(pace)
        ids = {node.id for node in version.description.nodes}
        if self.pace is Pace.FULL or self._slowest_node not in ids:
            self._slowest_node = None
        self._find_slowest_anew = True
        self._failure = None
        self._dark = False
        self._started_afresh_at = float("-inf")
        self._memory.pictures = without_missing(self._pictures_in_use())
        self._whole_effects.take(version.description.whole_effects, self._virtual)

    def go_on_from(self, other: "BuiltEffect") -> None:
        """Draw on from where other is, so that nothing jumps when this one takes
        its place: its time, what its nodes remember and what it hears."""
        with other.lock:
            memory, pace = other._memory.copy(), other._pace.pace
            memory.pictures = without_missing(memory.pictures)
            listener, signals = other._listener.copy(), other._signals
            heard_at, hit_at = other._heard_at, dict(other._hit_at)
        with self.lock:
            self._memory, self._pace = memory, PaceKeeper(pace)
            self._listener, self._signals = listener, signals
            self._heard_at, self._hit_at = heard_at, hit_at

    def take_over_from(self, other: "BuiltEffect") -> None:
        """go_on_from, when other is to leave its light for this one: its effects of
        LedFx run on in this one. If this one doesn't come to the light, call
        other.goes_on_itself."""
        self.go_on_from(other)
        with other.lock, self.lock:
            other._whole_effects.hand_over(self._whole_effects)
            # other may have other settings.
            self._whole_effects.take(self._running.description.whole_effects, None)

    def goes_on_itself(self) -> None:
        """Nothing took over from this one after all."""
        with self.lock:
            self._whole_effects.take_back(
                self._running.description.whole_effects, self._virtual
            )

    # ---- its pictures

    @property
    def pictures(self) -> Pictures:
        """Those that were read for it."""
        return self._memory.pictures

    def take_pictures(self, pictures: Pictures) -> None:
        """Have these ready, for a version that is to be tried out or shown."""
        with self.lock:
            self._memory.pictures = {**self._pictures_in_use(), **pictures}

    def _pictures_in_use(self) -> Pictures:
        """Those of the version that is drawn and of the one to go back to."""
        in_use = picture_srcs(self._running.description)
        if self._before is not None:
            in_use |= picture_srcs(self._before[0].description)
        held = self._memory.pictures
        return {src: picture for src, picture in held.items() if src in in_use}

    def _ask_for_pictures(self) -> None:
        """Have those read that the last frame lacked. So only an effect that is drawn
        reads any."""
        program = self._running.program
        if program is None:
            return
        lacking = program.pictures - self._memory.pictures.keys() - self._reading
        if lacking:
            self._reading |= lacking
            start_on_loop(self._ledfx.loop, self._read_pictures(lacking))

    async def _read_pictures(self, srcs: frozenset[str]) -> None:
        pictures = await self._ledfx.pictures.load(srcs)
        with self.lock:
            self._reading -= srcs
            self._memory.pictures = {**self._memory.pictures, **pictures}

    # ---- the sound

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        program = self._running.program
        if program is None:  # no frame yet
            return
        spectrum = self.melbank() if program.hears_spectrum else _NO_SPECTRUM
        hits_before = self._signals.hits
        self._signals = self._listener.hear(data, program.sources, spectrum)
        self._heard_at = timeit.default_timer()
        for name, count in self._signals.hits.items():
            if count != hits_before.get(name, 0):
                self._hit_at[name] = self._heard_at

    def _present_signals(self) -> Signals:
        """What was heard last. It says nothing about now once no block of audio has
        come for a while."""
        late = self._late_hits()
        if self.now - self._heard_at <= LOWS_VALID_SECONDS:
            return replace(self._signals, late=late)
        return Signals({}, self._signals.hits, _NO_SPECTRUM, late)

    def _late_hits(self) -> set[SourceName]:
        """The hits from before a pause in the drawing. The effect goes on hearing
        while its light isn't drawn: a paused one, or one with a draft on top."""
        virtual = self._virtual
        assert virtual is not None  # it draws only while it is on a light
        # At half the rate, a frame shows what came since the one before the last.
        frames_apart = 2 / (virtual.refresh_rate or _USUAL_REFRESH_RATE)
        longest = max(LONGEST_STEP_SECONDS, frames_apart)
        return {name for name, at in self._hit_at.items() if self.now - at > longest}

    # ---- the frames

    @override
    def render(self) -> None:
        virtual = self._virtual
        assert virtual is not None  # it draws only while it is on a light
        self._undrawn_s = min(self._undrawn_s + self.passed, LONGEST_STEP_SECONDS)
        if self._pace.pace.leaves_out_frames and not self.left_out_a_frame:
            self.left_out_a_frame = True
            return
        self.left_out_a_frame = False
        began, worked_before = timeit.default_timer(), time.thread_time()
        self._whole_effects.begin_frame()
        self._put(self._next_frame(virtual), _quarter_turns(virtual))
        self._ask_for_pictures()
        self._undrawn_s = 0.0
        ended, worked = timeit.default_timer(), time.thread_time() - worked_before
        by_effects = self._whole_effects
        self._pace.drew(
            ended - began,
            worked - by_effects.worked,
            budget_of(virtual, has_whole_effects=self._running.has_whole_effects),
            ended,
            by_effects.taken,
        )
        self._find_slowest_node(
            effects_take_most=by_effects.taken > (ended - began) / 2
        )

    def _find_slowest_node(self, *, effects_take_most: bool) -> None:
        """Once for each time that it is slowed down or changed. Two that take as long
        as each other would change places all the time."""
        if self.pace is Pace.FULL:
            self._slowest_node = None
        elif self._slowest_node is None or self._find_slowest_anew:
            self._find_slowest_anew = False
            program = self._running.program
            if effects_take_most:
                self._slowest_node = self._whole_effects.slowest
            elif program is not None:
                self._slowest_node = estimate_cost(program).dearest_node

    def _next_frame(self, light: Canvas) -> Floats:
        """The frame of the first way to go on that works, or a dark one."""
        grid = grid_of(light)
        signals = self._present_signals()
        for version, memory in self._ways_to_go_on():
            drawn_on = grid.halved() if self.pace.is_half_size else grid
            wall = Wall(light, light.shape, _quarter_turns(light), drawn_on)
            draw_whole_effect = partial(self._whole_effects.draw, wall=wall)
            try:
                frame = version.on(drawn_on).draw(
                    memory, self._undrawn_s, signals, draw_whole_effect
                )
            except Exception as error:  # noqa: BLE001 - logged by _note_failure
                self._note_failure(error)
                continue
            self._running, self._memory = version, memory
            self._note_success()
            return frame if drawn_on == grid else _enlarged(frame, grid)
        self._works_since = None
        self._dark = True
        return np.zeros((grid.rows, grid.columns, 3), np.float32)

    def _ways_to_go_on(self) -> Iterator[tuple[Version, Memory]]:
        """As it is; else with the version before, for good; else from the
        beginning, which a light that is dark tries again now and then. A version
        that has worked for a while starts afresh first."""
        if not self._dark:
            yield self._running, self._memory
            if self._before is not None:
                if self._has_worked_for_a_while():
                    self._works_since = None
                    yield self._running, self._memory.afresh()
                (before, pace), self._before = self._before, None
                self._pace = PaceKeeper(pace)
                # It may show other effects of LedFx, or these with other settings.
                call_on_loop(self._ledfx.loop, self._run_whole_effects)
                yield before, self._memory
                self._running = before
        if self.now - self._started_afresh_at >= _START_AFRESH_AFTER_S:
            self._started_afresh_at = self.now
            yield self._running, self._memory.afresh()

    def _run_whole_effects(self) -> None:
        """Those of the version that is drawn. Loop only."""
        with self.lock:
            wanted = self._running.description.whole_effects
            self._whole_effects.take(wanted, self._virtual)

    def _note_success(self) -> None:
        self._dark = False
        failed = self._whole_effects.failed
        if failed is not None and self._failure is None:  # the log has it already
            self._failure = Failure(failed, _PART_NOT_DRAWN)
        if self._works_since is None:
            self._works_since = self.now

    def _has_worked_for_a_while(self) -> bool:
        return (
            self._works_since is not None
            and self.now - self._works_since >= _WORKS_AFTER_S
        )

    def _note_failure(self, error: Exception) -> None:
        node_id = error.node_id if isinstance(error, NodeFailed) else None
        if self._failure is None:
            told = _NOT_DRAWN if node_id is None else _PART_NOT_DRAWN
            self._failure = Failure(node_id, told)
            _LOGGER.error(
                "%s could not be drawn (node %s)", self.name, node_id, exc_info=error
            )
        else:  # a dark light tries again for as long as it is on
            _LOGGER.warning(
                "%s still could not be drawn (node %s): %r",
                self.name,
                node_id,
                error.__cause__ or error,
            )

    def _put(self, frame: Floats, quarter_turns: int) -> None:
        """Write frame to the pixels, turned as the light is. Pixels that are left
        over after the last full row stay dark."""
        pixels = self.pixels
        assert pixels is not None  # as in render
        colors = np.rot90(frame, quarter_turns).reshape(-1, 3)[: len(pixels)]
        np.multiply(colors, 255, out=pixels[: len(colors)])
        pixels[len(colors) :] = 0
        if self._whole_effects.running:
            # They draw whole numbers, as does a Blender. What is left over from the
            # shares of 255 would be cut off to the next lower one.
            np.rint(pixels, out=pixels)


def _enlarged(frame: Floats, grid: Grid) -> Floats:
    """A frame of half the size, with each pixel as a square of four."""
    return frame.repeat(2, axis=0).repeat(2, axis=1)[: grid.rows, : grid.columns]
