"""Random formulas, good and bad. Each seed is a test of its own, so a failure
says which one to run again."""

import ast
import random

import numpy as np
import pytest

from ledfx.effect_builder.formula import (
    FUNCTIONS,
    MAX_LENGTH,
    Call,
    FormulaRefused,
    Name,
    Number,
    Numbers,
    Tree,
    parse_formula,
)

SEEDS = range(20)
FORMULAS_PER_SEED = 150
NAMES = ("x", "y", "t", "bass", "kick")

_NUMBERS = ("0", "1", "2", "0.5", ".25", "3.", "1e3", "1e-6", "1000000", "7")
_COMPARISONS: dict[type[ast.cmpop], str] = {
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
}
_ARITHMETIC: dict[type[ast.operator], str] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.Mod: "%",
    ast.Pow: "**",
}
_EXTREMES = (0.0, -0.0, 1.0, -1.0, 0.5, 1e6, -1e6, 1e-40, 3e38, -3e38)
_PIECES = (
    *NAMES,
    *FUNCTIONS,
    *_NUMBERS,
    *_COMPARISONS.values(),
    *_ARITHMETIC.values(),
    *("(", ")", ",", " ", "\t", "\n", ".", "e", "^", "=", "_", "1e999", "0x1", "1j"),
    *("__class__", "import", "lambda", "\0", "é", "２", "\ud800", "😀", '"', "'", "#"),
)


def _random_formula(rng: random.Random, levels: int) -> str:
    """A formula of our grammar, with no more brackets than it needs to be
    read: how its operators bind is for the parser to find out."""
    if levels == 0:
        return rng.choice((*NAMES, *_NUMBERS))

    def part() -> str:
        return _random_formula(rng, levels - 1)

    space = rng.choice(("", " "))
    match rng.randrange(8):
        case 0:
            return f"({part()}{space}{rng.choice(list(_COMPARISONS.values()))}{part()})"
        case 1:
            return f"{rng.choice('+-')}{space}{part()}"
        case 2:
            return f"({part()})"
        case 3 | 4:
            name = rng.choice(list(FUNCTIONS))
            function = FUNCTIONS[name]
            count = rng.randint(function.least, min(function.most, 3))
            return f"{name}({', '.join(part() for _ in range(count))})"
        case _:
            operator = rng.choice(list(_ARITHMETIC.values()))
            return f"{part()}{space}{operator}{space}{part()}"


def _as_python_reads_it(node: ast.expr) -> Tree:
    """Python's own tree of a formula, as ours. Both grammars bind alike."""
    match node:
        case ast.Constant(value=int() | float() as value):
            return Number(float(value))
        case ast.Name(id=name):
            return Name(name)
        case ast.UnaryOp(op=ast.UAdd(), operand=operand):
            return _as_python_reads_it(operand)
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return Call("-x", (_as_python_reads_it(operand),))
        case ast.BinOp(left=left, op=operator, right=right):
            symbol = _ARITHMETIC[type(operator)]
            return Call(symbol, (_as_python_reads_it(left), _as_python_reads_it(right)))
        case ast.Compare(left=left, ops=[operator], comparators=[right]):
            symbol = _COMPARISONS[type(operator)]
            return Call(symbol, (_as_python_reads_it(left), _as_python_reads_it(right)))
        case ast.Call(func=ast.Name(id=name), args=arguments):
            return Call(name, tuple(_as_python_reads_it(part) for part in arguments))
        case _:
            raise AssertionError(f"no part of a formula: {ast.dump(node)}")


def _extreme_values(rng: random.Random) -> dict[str, Numbers]:
    columns = np.array(rng.choices(_EXTREMES, k=5), dtype=np.float32).reshape(1, 5)
    rows = np.array(rng.choices(_EXTREMES, k=3), dtype=np.float32).reshape(3, 1)
    others = {name: np.float32(rng.choice(_EXTREMES)) for name in NAMES[2:]}
    return {"x": columns, "y": rows, **others}


@pytest.mark.parametrize("seed", SEEDS)
def test_a_formula_binds_as_python_does(seed: int) -> None:
    rng = random.Random(seed)
    read = 0
    for _ in range(FORMULAS_PER_SEED):
        text = _random_formula(rng, rng.randint(0, 4))
        try:
            formula = parse_formula(text, NAMES)
        except FormulaRefused:  # over a limit
            continue
        read += 1
        expected = _as_python_reads_it(ast.parse(text, mode="eval").body)
        assert formula.tree == expected, text
    assert read > FORMULAS_PER_SEED / 2


@pytest.mark.parametrize("seed", SEEDS)
def test_every_result_is_a_number_in_the_range(seed: int) -> None:
    rng = random.Random(seed)
    for _ in range(FORMULAS_PER_SEED):
        text = _random_formula(rng, rng.randint(0, 4))
        try:
            formula = parse_formula(text, NAMES)
        except FormulaRefused:
            continue
        values = _extreme_values(rng)
        lowest, highest = rng.choice(((0, 1), (-5, 5), (0.05, 4), (-3, -1)))
        with np.errstate(all="raise"):
            result = formula.value(values, lowest, highest)
        assert result.dtype == np.float32, text
        assert np.broadcast_shapes(result.shape, (3, 5)) == (3, 5), text
        assert np.all(result >= np.float32(lowest)), text
        assert np.all(result <= np.float32(highest)), text


@pytest.mark.parametrize("seed", SEEDS)
def test_nonsense_is_refused_and_nothing_else_happens(seed: int) -> None:
    rng = random.Random(seed)
    for _ in range(FORMULAS_PER_SEED):
        if rng.random() < 0.5:
            text = "".join(rng.choices(_PIECES, k=rng.randint(0, 60)))
        else:
            characters = list(_random_formula(rng, 3))
            for _change in range(rng.randint(1, 3)):
                place = rng.randrange(len(characters))
                characters[place] = rng.choice(_PIECES)
            text = "".join(characters)
        try:
            parse_formula(text, NAMES)
        except FormulaRefused as refused:
            assert refused.problems
            for problem in refused.problems:
                assert problem.message
                assert 0 <= problem.position <= min(len(text), MAX_LENGTH), text
