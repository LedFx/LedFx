"""How long a frame of a built effect should take, before it runs.

The numbers were measured on one core of a desktop PC on 2026-12-22, with the
settings and values that take longest, and rounded up. A formula can bring such
values about at any time.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property

from ledfx.effect_builder.description import Node
from ledfx.effect_builder.formula import Call, Tree
from ledfx.effect_builder.formula import Name as FormulaName
from ledfx.effect_builder.frame import Grid
from ledfx.effect_builder.parameters import ByFormula
from ledfx.effect_builder.program import Program


@dataclass(frozen=True)
class _Time:
    us: float
    ns_per_pixel: float

    def ms(self, pixels: int) -> float:
        return self.us / 1000 + self.ns_per_pixel * pixels / 1_000_000


_NODE_TIMES: Mapping[str, _Time] = {
    "solid": _Time(5, 10),
    "gradient": _Time(20, 25),
    "steps": _Time(20, 10),
    "waves": _Time(20, 25),
    "bars": _Time(25, 30),
    "sparks": _Time(40, 40),
    "noise": _Time(110, 25),
    "spectrum": _Time(80, 20),
    "shape": _Time(60, 35),
    # Of a line whose letters are drawn: that is once, for a new text or size.
    "text": _Time(150, 20),
    "picture": _Time(100, 60),
    # Nobody knows before it runs, and it is never too much.
    "effect": _Time(0, 0),
    "layer": _Time(12, 25),
}

_STEP_US = 2.0
_USUAL_STEP_NS = 1.0
_STEP_NS: Mapping[str, float] = {
    "%": 4,
    "**": 7,
    "clamp": 4,
    "fract": 3,
    "sin": 5,
    "cos": 5,
    "wave": 6,
    "tri": 4,
    "smoothstep": 11,
    "mix": 6,
}


@dataclass(frozen=True)
class Cost:
    """What a frame takes, in milliseconds."""

    # Of each node, with its formulas.
    by_node: Mapping[str, float]

    @cached_property
    def total(self) -> float:
        return sum(self.by_node.values())

    @property
    def dearest_node(self) -> str | None:
        return max(self.by_node, key=self.by_node.__getitem__, default=None)


def estimate_cost(program: Program) -> Cost:
    """What a frame of program should take on the PC that was measured."""
    return Cost({node.id: _node_ms(node, program.grid) for node in program.nodes})


def _node_ms(node: Node, grid: Grid) -> float:
    formulas = [
        value.formula.tree
        for _name, value in node.params
        if isinstance(value, ByFormula)
    ]
    own = _NODE_TIMES[node.type].ms(grid.rows * grid.columns)
    return own + sum(_formula_ms(tree, grid) for tree in formulas)


def _formula_ms(tree: Tree, grid: Grid) -> float:
    return sum(
        _Time(_STEP_US, _step_ns(call)).ms(_size(call, grid)) for call in _calls(tree)
    )


def _step_ns(call: Call) -> float:
    if call.operation in ("min", "max"):  # one after the other
        return _USUAL_STEP_NS * (len(call.arguments) - 1)
    return _STEP_NS.get(call.operation, _USUAL_STEP_NS)


def _calls(tree: Tree) -> list[Call]:
    if not isinstance(tree, Call):
        return []
    return [tree, *(call for part in tree.arguments for call in _calls(part))]


def _size(tree: Tree, grid: Grid) -> int:
    """How many numbers the result has: with x one for each column, with y one
    for each row."""
    names = _names(tree)
    return (grid.columns if "x" in names else 1) * (grid.rows if "y" in names else 1)


def _names(tree: Tree) -> set[str]:
    match tree:
        case FormulaName(name):
            return {name}
        case Call(_operation, arguments):
            return {name for part in arguments for name in _names(part)}
        case _:
            return set()
