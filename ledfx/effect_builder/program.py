"""A built effect that runs: its nodes in order for one shape of light, and what
it remembers from frame to frame.

A Program never changes, so any thread may hold it. All that changes is in the
Memory, which belongs to one running effect. A changed effect is another Program
that goes on with the same Memory.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace

import numpy as np

from ledfx.configuration.fields import picture_settings
from ledfx.effect_builder.description import Description, Node
from ledfx.effect_builder.drawing import DRAWERS, Drawer
from ledfx.effect_builder.follow import FollowedLevel, Response, Signals
from ledfx.effect_builder.formula import Formula, Numbers
from ledfx.effect_builder.frame import DARK, Floats, Grid, Image, Moment
from ledfx.effect_builder.node_types import (
    EffectParams,
    LayerParams,
    Params,
    PictureParams,
    SparksParams,
    StepsParams,
)
from ledfx.effect_builder.parameters import (
    TIME,
    ByFormula,
    Follow,
    Number,
    number_of,
)
from ledfx.effect_builder.pictures import Pictures
from ledfx.effect_builder.sources import SOURCES, SourceName
from ledfx.images import is_url
from ledfx.utils import builtin_src

# In float32 the time of a whole day moves in steps of 8 ms, and what it moves
# gets rough.
TIME_STARTS_AGAIN_AFTER = 3600.0

# The next picture of the effect of LedFx that a node shows, as large as the grid.
DrawWholeEffect = Callable[[str], Image]


def _black(_node_id: str) -> Image:
    """A DrawWholeEffect for who runs none."""
    return DARK


class NodeFailed(Exception):
    """A node could not be drawn. The cause has the error itself."""

    def __init__(self, node_id: str) -> None:
        super().__init__(f"Node {node_id!r} could not be drawn")
        self.node_id = node_id


@dataclass
class Memory:
    """What one running effect remembers."""

    seconds: float = 0.0
    drawers: dict[str, Drawer] = field(default_factory=dict)
    levels: Mapping[Response, FollowedLevel] = field(default_factory=dict)
    # The count of each hit at the last frame.
    hits_seen: Mapping[SourceName, int] = field(default_factory=dict)
    # The program that drew last.
    program: Program | None = None
    # Those that were read for it, by src. A node draws nothing until its own is here.
    pictures: Pictures = field(default_factory=dict)

    def afresh(self) -> Memory:
        """Of an effect that starts again: only its pictures stay."""
        return Memory(pictures=self.pictures)

    def copy(self) -> Memory:
        """For a trial frame that must leave the running effect alone."""
        return Memory(
            self.seconds,
            copy.deepcopy(self.drawers),
            self.levels,
            self.hits_seen,
            self.program,
            self.pictures,
        )


@dataclass(frozen=True)
class FollowingSetting:
    # Its node and its name there.
    place: tuple[str, str]
    setting: Follow
    response: Response


@dataclass(frozen=True)
class FormulaSetting:
    setting: ByFormula
    lowest: float
    highest: float

    @property
    def formula(self) -> Formula:
        return self.setting.formula


@dataclass(frozen=True)
class Program:
    """See compile_program."""

    grid: Grid
    # Each after the nodes it uses.
    nodes: tuple[Node, ...]
    output: str | None
    followed: tuple[FollowingSetting, ...]
    formulas: tuple[FormulaSetting, ...]
    # Every level that a setting or a formula uses.
    responses: frozenset[Response]
    # Every source that it hears, for a setting, a formula or a burst.
    sources: frozenset[SourceName]
    hears_spectrum: bool
    # The value of each palette id that it uses.
    palette: Mapping[str, str]
    # The src of each picture that it draws.
    pictures: frozenset[str]
    # The type of each node whose memory stays, also of a hidden one. An effect of LedFx
    # keeps its own.
    kept: Mapping[str, str]

    def draw(
        self,
        memory: Memory,
        passed: float,
        signals: Signals,
        draw_whole_effect: DrawWholeEffect = _black,
    ) -> Floats:
        """The next frame, passed seconds after the one before: rows, columns,
        and red, green and blue from 0 to 1. The array is the caller's."""
        seconds = (memory.seconds + passed) % TIME_STARTS_AGAIN_AFTER
        hits = _new_hits(memory.hits_seen, signals)
        levels = {
            response: level.after(response, signals, hits, passed)
            for response, level in self._levels_to_go_on(memory).items()
        }
        drawers = self._drawers_to_go_on(memory)
        moment = Moment(
            self.grid,
            passed,
            hits,
            signals.spectrum,
            self._work_out(levels, seconds),
            self.palette,
            memory.pictures,
            signals.levels.get("bar") if signals.has_beat else None,
        )
        images: dict[str, Image] = {}
        for node in self.nodes:
            inputs = {
                name: images[used]
                for name, used in node.inputs.items()
                if used in images
            }
            try:
                images[node.id] = (
                    drawers[node.id].draw(node.params, moment, inputs)
                    if not isinstance(node.params, EffectParams)
                    else DARK
                    if node.effect is None
                    else draw_whole_effect(node.id)
                )
            except Exception as error:
                raise NodeFailed(node.id) from error
        # Only now, so that after a failure another program can draw this frame. A
        # node that drew before the failure keeps its step of this one frame: to
        # undo it would take a copy of every node in every frame.
        memory.seconds = seconds
        memory.hits_seen = signals.hits
        memory.levels = levels
        memory.drawers = drawers
        memory.program = self
        color = (DARK if self.output is None else images[self.output]).color
        shape = (self.grid.rows, self.grid.columns, 3)
        return np.array(np.broadcast_to(color, shape), dtype=np.float32, order="C")

    def _drawers_to_go_on(self, memory: Memory) -> dict[str, Drawer]:
        """The state of each node: that from before, if the node is still there
        with the same type."""
        if memory.program is self:
            return memory.drawers
        drawers: dict[str, Drawer] = {}
        for node_id, node_type in self.kept.items():
            before = memory.drawers.get(node_id)
            drawer_type = DRAWERS[node_type]
            same = isinstance(before, drawer_type)
            drawers[node_id] = before if same else drawer_type()
        return drawers

    def _levels_to_go_on(self, memory: Memory) -> Mapping[Response, FollowedLevel]:
        """Each level as it was. If a setting has new times, its level goes on
        from the one that the same setting had."""
        if memory.program is self:
            return memory.levels
        levels = dict(memory.levels)
        before = memory.program.followed if memory.program else ()
        responses_before = {followed.place: followed.response for followed in before}
        for followed in self.followed:
            old = responses_before.get(followed.place)
            if old is not None and old.source == followed.response.source:
                levels.setdefault(followed.response, memory.levels[old])
        return {
            response: levels.get(response, FollowedLevel())
            for response in self.responses
        }

    def _work_out(
        self, levels: Mapping[Response, FollowedLevel], seconds: float
    ) -> dict[int, Numbers]:
        """The present value of each setting that has no plain one."""
        worked_out: dict[int, Numbers] = {}
        for followed in self.followed:
            setting = followed.setting
            share = levels[followed.response].value
            value = setting.from_ + (setting.to - setting.from_) * share
            worked_out[id(setting)] = np.float32(value)
        if self.formulas:
            values = self._names(levels, seconds)
            for by_formula in self.formulas:
                worked_out[id(by_formula.setting)] = by_formula.formula.value(
                    values, by_formula.lowest, by_formula.highest
                )
        return worked_out

    def _names(
        self, levels: Mapping[Response, FollowedLevel], seconds: float
    ) -> dict[str, Numbers]:
        """The value of every name that a formula of this program can use."""
        names: dict[str, Numbers] = {
            "x": self.grid.x,
            "y": self.grid.y,
            TIME: np.float32(seconds),
        }
        for response, level in levels.items():
            if response == Response.usual(response.source):
                names[response.source] = np.float32(level.value)
        return names


def _new_hits(seen: Mapping[SourceName, int], signals: Signals) -> set[SourceName]:
    """The hits that came since the last frame, which had seen so many of each.
    One that was not counted then, as before the first frame, did not come now. Two
    of the same kind in one frame show as one."""
    return {
        name
        for name, count in signals.hits.items()
        if count > seen.get(name, count) and name not in signals.late
    }


# ---- compiling --------------------------------------------------------------


def picture_srcs(description: Description) -> set[str]:
    """The pictures that a description draws itself, also in a node that isn't drawn.
    Its effects of LedFx read their own."""
    return _pictures_of(description.nodes)


def all_pictures(description: Description) -> set[str]:
    """picture_srcs, and the pictures of its effects of LedFx."""
    in_effects = {
        src
        for node in description.nodes
        if node.effect is not None
        for name in picture_settings(type(node.effect.settings))
        if (src := node.effect.settings.as_dict().get(name)) and isinstance(src, str)
    }
    return picture_srcs(description) | in_effects


def pictures_to_have(description: Description) -> set[str]:
    """Those of all_pictures that LedFx is to have: one from the web is on no list."""
    with_builtin_names = map(builtin_src, all_pictures(description))
    return {src for src in with_builtin_names if src and not is_url(src)}


def _pictures_of(nodes: Iterable[Node]) -> set[str]:
    return {
        node.params.image
        for node in nodes
        if isinstance(node.params, PictureParams) and node.params.image
    }


def compile_program(
    description: Description, grid: Grid, palette: Mapping[str, str]
) -> Program:
    """The description made ready to draw on grid. palette has the value of each
    palette id that it uses (see palette_ids)."""
    nodes = tuple(_shown_nodes(description))
    followed: list[FollowingSetting] = []
    formulas: list[FormulaSetting] = []
    for node in nodes:
        for name, number, setting in _numbers(node.params):
            if isinstance(setting, Follow):
                place = (node.id, name)
                followed.append(FollowingSetting(place, setting, Response.of(setting)))
            elif isinstance(setting, ByFormula):
                formulas.append(FormulaSetting(setting, number.lowest, number.highest))
    names = {name for by_formula in formulas for name in by_formula.formula.names}
    in_formulas = {Response.usual(source) for source in SOURCES if source in names}
    responses = in_formulas | {setting.response for setting in followed}
    in_nodes = {source for node in nodes for source in _heard_by(node.params)}
    return Program(
        grid=grid,
        nodes=nodes,
        output=description.output,
        followed=tuple(followed),
        formulas=tuple(formulas),
        responses=frozenset(responses),
        sources=frozenset(response.source for response in responses) | in_nodes,
        hears_spectrum=any(node.type == "spectrum" for node in nodes),
        palette=dict(palette),
        pictures=frozenset(_pictures_of(nodes)),
        kept={
            node.id: node.type
            for node in description.drawn_nodes
            if node.type in DRAWERS
        },
    )


def _shown_nodes(description: Description) -> Iterator[Node]:
    """The nodes that the output needs. A hidden layer shows only what is below
    it, so the rest of its inputs need not be drawn."""
    by_id = {node.id: _without_what_is_hidden(node) for node in description.drawn_nodes}
    needed = {description.output}
    # Backwards, each node comes before those it uses.
    for node in reversed(by_id.values()):
        if node.id in needed:
            needed.update(node.inputs.values())
    return (node for node in by_id.values() if node.id in needed)


def _without_what_is_hidden(node: Node) -> Node:
    """A hidden layer with no other setting and only the input below."""
    if not isinstance(node.params, LayerParams) or not node.params.hidden:
        return node
    below = {name: used for name, used in node.inputs.items() if name == "below"}
    return replace(node, params=LayerParams(hidden=True), inputs=below)


def _numbers(params: Params) -> Iterator[tuple[str, Number, object]]:
    """Each number of params: its name, what it can be, and its setting."""
    for name, model_field in type(params).model_fields.items():
        number = number_of(model_field)
        if number is not None:
            yield name, number, getattr(params, name)


def _heard_by(params: Params) -> set[SourceName]:
    """The sources that a node uses besides those its settings follow."""
    match params:
        case SparksParams(on=hit) if hit != "never":
            return {hit}
        case StepsParams():
            return {"bar"}
        case _:
            return set()
