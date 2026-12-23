"""Formulas: one expression that works out a setting of a built effect, such as
"0.2 + 0.8 * bass * (1 - x)".

People can open an effect that somebody else made, so a formula is untrusted
text. It is never handed to Python. A small parser turns it into a tree of
numbers, names and calls to the operations listed here, and refuses everything
else. The limits below bound how long working one out can take.

The numbers are float32: one for the whole light, or an array with one per
column, per row or per pixel, which numpy broadcasts.
"""

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import cast

import numpy as np
from numpy.typing import NDArray

from ledfx.messages import Message

Numbers = np.float32 | NDArray[np.float32]

MAX_LENGTH = 500
MAX_STEPS = 100
MAX_DEPTH = 20
MAX_NUMBER = 1_000_000.0
MAX_EXPONENT = 16.0
# Found in one formula; the rest waits until these are mended.
MAX_PROBLEMS = 10

_HALF = np.float32(0.5)
_ONE = np.float32(1)
_TWO = np.float32(2)
_ZERO = np.float32(0)
_FULL_TURN = np.float32(2 * np.pi)
_CONSTANTS = {"pi": float(np.pi)}


@dataclass(frozen=True)
class FormulaProblem:
    """What is wrong with a formula, and at which character (from 0)."""

    position: int
    told: Message

    @property
    def message(self) -> str:
        return str(self.told)


class FormulaRefused(ValueError):
    """A formula that can't be used, with everything found wrong with it."""

    def __init__(self, problems: Collection[FormulaProblem]) -> None:
        self.problems = tuple(sorted(problems, key=lambda problem: problem.position))
        super().__init__("; ".join(problem.message for problem in self.problems))


# ---- the operations --------------------------------------------------------


def _remainder(value: Numbers, divisor: Numbers) -> Numbers:
    # As np.mod, which takes 20 times as long.
    return value - divisor * np.floor(value / divisor)


def _power(base: Numbers, exponent: Numbers) -> Numbers:
    """base ** exponent, with the exponent kept within its limit. A number below
    0 has only whole powers, and only the same one for the whole light.

    Not np.power: that takes 30 times as long when its results leave the range
    of float32, so a formula could stall every light."""
    limit = np.float32(MAX_EXPONENT)
    exponent = np.clip(exponent, -limit, limit)
    if exponent.ndim == 0 and float(exponent).is_integer():
        return _whole_power(base, int(exponent))
    # Anything ** 0 is 1, which exp and log can't tell for a base of 0.
    return np.where(exponent == 0, _ONE, np.exp(exponent * np.log(base)))


def _whole_power(base: Numbers, exponent: int) -> Numbers:
    """By squaring: base ** 5 is base * base ** 4."""
    result: Numbers = _ONE
    square = base
    remaining = abs(exponent)
    while remaining:
        if remaining % 2:
            result = cast(Numbers, result * square)
        remaining //= 2
        if remaining:
            square = square * square
    return _ONE / result if exponent < 0 else result


def _truth(condition: np.bool | NDArray[np.bool]) -> Numbers:
    return condition.astype(np.float32)


def _less(left: Numbers, right: Numbers) -> Numbers:
    return _truth(np.less(left, right))


def _less_or_equal(left: Numbers, right: Numbers) -> Numbers:
    return _truth(np.less_equal(left, right))


def _greater(left: Numbers, right: Numbers) -> Numbers:
    return _truth(np.greater(left, right))


def _greater_or_equal(left: Numbers, right: Numbers) -> Numbers:
    return _truth(np.greater_equal(left, right))


def _smallest(first: Numbers, *others: Numbers) -> Numbers:
    for other in others:
        first = np.minimum(first, other)
    return first


def _largest(first: Numbers, *others: Numbers) -> Numbers:
    for other in others:
        first = np.maximum(first, other)
    return first


def _clamp(value: Numbers, low: Numbers, high: Numbers) -> Numbers:
    return np.minimum(np.maximum(value, low), high)


def _fract(value: Numbers) -> Numbers:
    return value - np.floor(value)


def _sin(angle: Numbers) -> Numbers:
    # numpy is many times slower for large angles, so take whole turns off.
    return np.sin(_remainder(angle, _FULL_TURN))


def _cos(angle: Numbers) -> Numbers:
    return np.cos(_remainder(angle, _FULL_TURN))


def _wave(turns: Numbers) -> Numbers:
    return _HALF - _HALF * np.cos(_fract(turns) * _FULL_TURN)


def _triangle(turns: Numbers) -> Numbers:
    return _ONE - np.abs(_TWO * _fract(turns) - _ONE)


def _step(edge: Numbers, value: Numbers) -> Numbers:
    return _greater_or_equal(value, edge)


def _smoothstep(start: Numbers, end: Numbers, value: Numbers) -> Numbers:
    share = _clamp(cast(Numbers, (value - start) / (end - start)), _ZERO, _ONE)
    return cast(Numbers, share * share * (np.float32(3) - _TWO * share))


def _mix(first: Numbers, second: Numbers, share: Numbers) -> Numbers:
    return cast(Numbers, first + (second - first) * share)


def _where(condition: Numbers, then: Numbers, otherwise: Numbers) -> Numbers:
    return np.where(np.not_equal(condition, _ZERO), then, otherwise)


@dataclass(frozen=True)
class Operation:
    """An operator or a function: what works it out, and how many arguments it
    takes."""

    run: Callable[..., Numbers]
    least: int
    most: int


_NEGATIVE = "-x"  # in a tree; no text can name it
OPERATORS: Mapping[str, Operation] = {
    _NEGATIVE: Operation(np.negative, 1, 1),
    "+": Operation(np.add, 2, 2),
    "-": Operation(np.subtract, 2, 2),
    "*": Operation(np.multiply, 2, 2),
    "/": Operation(np.divide, 2, 2),
    "%": Operation(_remainder, 2, 2),
    "**": Operation(_power, 2, 2),
    "<": Operation(_less, 2, 2),
    "<=": Operation(_less_or_equal, 2, 2),
    ">": Operation(_greater, 2, 2),
    ">=": Operation(_greater_or_equal, 2, 2),
}
FUNCTIONS: Mapping[str, Operation] = {
    "abs": Operation(np.abs, 1, 1),
    "min": Operation(_smallest, 2, 8),
    "max": Operation(_largest, 2, 8),
    "clamp": Operation(_clamp, 3, 3),
    "floor": Operation(np.floor, 1, 1),
    "fract": Operation(_fract, 1, 1),
    "sqrt": Operation(np.sqrt, 1, 1),
    "exp": Operation(np.exp, 1, 1),
    "sin": Operation(_sin, 1, 1),
    "cos": Operation(_cos, 1, 1),
    "wave": Operation(_wave, 1, 1),
    "tri": Operation(_triangle, 1, 1),
    "step": Operation(_step, 2, 2),
    "smoothstep": Operation(_smoothstep, 3, 3),
    "mix": Operation(_mix, 3, 3),
    "where": Operation(_where, 3, 3),
}
_OPERATIONS: Mapping[str, Operation] = {**OPERATORS, **FUNCTIONS}


# ---- the tree --------------------------------------------------------------


@dataclass(frozen=True)
class Number:
    value: float


@dataclass(frozen=True)
class Name:
    name: str


@dataclass(frozen=True)
class Call:
    """An operator or a function with its arguments."""

    operation: str
    arguments: tuple["Tree", ...]


Tree = Number | Name | Call


def _work_out(tree: Tree, values: Mapping[str, Numbers]) -> Numbers:
    match tree:
        case Number(value):
            return np.float32(value)
        case Name(name):
            return values[name]
        case Call(operation, arguments):
            return _OPERATIONS[operation].run(
                *(_work_out(argument, values) for argument in arguments)
            )


@dataclass(frozen=True)
class Formula:
    """A formula that has been checked."""

    text: str
    tree: Tree
    # The names it uses, each with the position of its first use.
    names: Mapping[str, int] = field(compare=False)

    def value(
        self, values: Mapping[str, Numbers], lowest: float, highest: float
    ) -> Numbers:
        """The result, never outside lowest to highest. values has a number for
        each of names. Where there is no result, as for 0 / 0, it is 0, or the
        nearest number in the range."""
        with np.errstate(all="ignore"):
            result = np.clip(
                _work_out(self.tree, values), np.float32(lowest), np.float32(highest)
            )
        missing = np.isnan(result)
        if missing.any():
            stand_in = np.float32(min(max(0.0, lowest), highest))
            result = np.where(missing, stand_in, result)
        return result


# ---- the parser ------------------------------------------------------------

_TOKEN = re.compile(
    r"""\s*(?:
        (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
      | (?P<name>[A-Za-z_][A-Za-z_0-9]*)
      | (?P<symbol>\*\*|<=|>=|[-+*/%<>(),])
      | (?P<unknown>\S)
      | (?P<end>$)
    )""",
    re.VERBOSE | re.ASCII,
)
_COMPARISONS = frozenset({"<", "<=", ">", ">="})
# What to write in place of a character that other languages have there.
_HINTS = {
    "^": Message(
        "formula_with_caret",
        "'^' can't be used in a formula: write a power as **",
    ),
    "=": Message(
        "formula_with_equals_sign",
        "'=' can't be used in a formula: a formula has no =",
    ),
    "!": Message(
        "formula_with_exclamation_mark",
        "'!' can't be used in a formula: a formula has no !",
    ),
    "?": Message(
        "formula_with_question_mark",
        "'?' can't be used in a formula: write a choice as"
        " where(condition, then, otherwise)",
    ),
    "&": Message(
        "formula_with_and_sign",
        "'&' can't be used in a formula: multiply two conditions to ask for both",
    ),
    "|": Message(
        "formula_with_or_sign",
        "'|' can't be used in a formula: use max to ask for either of two conditions",
    ),
}


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str
    position: int


def _tokens(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    while not tokens or tokens[-1].kind != "end":
        match = _TOKEN.match(text, position)
        # One of the groups matches whatever is left, and lastgroup names it.
        assert match is not None
        kind = match.lastgroup
        assert kind is not None
        start = match.start(kind)
        if kind == "unknown":
            character = match[kind]
            raise _Unreadable(
                start,
                _HINTS.get(character)
                or Message(
                    "formula_character_not_allowed",
                    "'{character}' can't be used in a formula",
                    character=character,
                ),
            )
        tokens.append(_Token(kind, match[kind], start))
        position = match.end()
    return tokens


class _Unreadable(Exception):
    """The parser can't go on from here."""

    def __init__(self, position: int, told: Message) -> None:
        super().__init__(str(told))
        self.problem = FormulaProblem(position, told)


class _Parser:
    """Reads a formula from left to right, one method for each level of
    precedence, the loosest first.

    Something that can't be read ends it. A wrong name or number does not, so
    that all of those are found at once."""

    def __init__(self, text: str, names: Collection[str]) -> None:
        self._tokens = _tokens(text)
        self._next = 0
        self._allowed_names = names
        self._depth = 0
        self._steps = 0
        self.names: dict[str, int] = {}
        self.problems: list[FormulaProblem] = []

    def whole(self) -> Tree:
        if self._peek().kind == "end":
            raise _Unreadable(0, Message("formula_empty", "The formula is empty"))
        tree = self._comparison()
        token = self._peek()
        if token.kind != "end":
            raise self._unexpected(token)
        return tree

    # ---- from loose to tight

    def _comparison(self) -> Tree:
        left = self._sum()
        operator = self._take(*_COMPARISONS)
        if operator is None:
            return left
        tree = self._call(operator, (left, self._sum()))
        second = self._peek()
        if second.text in _COMPARISONS:
            raise _Unreadable(
                second.position,
                Message(
                    "formula_compares_three",
                    "Compare two values at a time: (a < b) * (b < c) asks for both",
                ),
            )
        return tree

    def _sum(self) -> Tree:
        tree = self._product()
        while operator := self._take("+", "-"):
            tree = self._call(operator, (tree, self._product()))
        return tree

    def _product(self) -> Tree:
        tree = self._signed()
        while operator := self._take("*", "/", "%"):
            tree = self._call(operator, (tree, self._signed()))
        return tree

    def _signed(self) -> Tree:
        """A power with any signs before it: -x ** 2 is -(x ** 2)."""
        sign = self._take("-", "+")
        if sign is None:
            return self._raised()
        self._enter(sign)
        tree = self._signed()
        self._leave()
        if sign.text == "+":
            return tree
        return self._call(_Token("symbol", _NEGATIVE, sign.position), (tree,))

    def _raised(self) -> Tree:
        base = self._single()
        operator = self._take("**")
        if operator is None:
            return base
        self._enter(operator)
        exponent = self._signed()  # so 2 ** -1 works, and 2 ** 3 ** 2 is 2 ** 9
        self._leave()
        self._check_exponent(exponent, operator)
        return self._call(operator, (base, exponent))

    def _single(self) -> Tree:
        token = self._advance()
        if token.kind == "number":
            return self._number(token)
        if token.kind == "name":
            if self._peek().text == "(":
                return self._function(token)
            return self._name(token)
        if token.text == "(":
            self._enter(token)
            tree = self._comparison()
            self._close(token)
            self._leave()
            return tree
        raise self._unexpected(token)

    # ---- the parts

    def _number(self, token: _Token) -> Tree:
        value = float(token.text)
        if value > MAX_NUMBER:
            self._refuse(
                token,
                Message(
                    "formula_number_too_large",
                    "A number can be at most {most}",
                    most=int(MAX_NUMBER),
                ),
            )
        return Number(value)

    def _name(self, token: _Token) -> Tree:
        name = token.text
        if name in _CONSTANTS:
            return Number(_CONSTANTS[name])
        if name in FUNCTIONS:
            self._refuse(
                token,
                Message(
                    "formula_brackets_missing",
                    "{function} needs its values in brackets: {function}(...)",
                    function=name,
                ),
            )
        elif name not in self._allowed_names:
            known = [*self._allowed_names, *_CONSTANTS]
            self._refuse(token, _no_such_name(name, known))
        else:
            self.names.setdefault(name, token.position)
        return Name(name)

    def _function(self, token: _Token) -> Tree:
        name = token.text
        opening = self._advance()
        self._enter(opening)
        arguments: list[Tree] = []
        if self._peek().text != ")":
            arguments.append(self._comparison())
            while self._take(","):
                arguments.append(self._comparison())
        self._close(opening)
        self._leave()
        function = FUNCTIONS.get(name)
        if function is None:
            if name in self._allowed_names or name in _CONSTANTS:
                self._refuse(
                    token,
                    Message(
                        "formula_value_is_no_function",
                        "{name} is a value, not a function",
                        name=name,
                    ),
                )
            else:
                self._refuse(token, _no_such_function(name))
        elif not function.least <= len(arguments) <= function.most:
            self._refuse(token, _wrong_count(name, function, len(arguments)))
        return self._call(token, tuple(arguments))

    def _call(self, token: _Token, arguments: tuple[Tree, ...]) -> Tree:
        self._steps += 1
        if self._steps > MAX_STEPS:
            raise _Unreadable(
                token.position,
                Message(
                    "formula_too_many_steps",
                    "A formula can have at most {most} steps",
                    most=MAX_STEPS,
                ),
            )
        return Call(token.text, arguments)

    def _check_exponent(self, exponent: Tree, operator: _Token) -> None:
        """Refuse a written exponent that is too large. One that is worked out
        is kept within the same limit."""
        match exponent:
            case Number(value) | Call("-x", (Number(value),)) if value > MAX_EXPONENT:
                self._refuse(
                    operator,
                    Message(
                        "formula_exponent_too_large",
                        "An exponent can be from -{most} to {most}",
                        most=int(MAX_EXPONENT),
                    ),
                )
            case _:
                pass

    # ---- the tokens

    def _peek(self) -> _Token:
        return self._tokens[self._next]

    def _advance(self) -> _Token:
        token = self._peek()
        if token.kind != "end":
            self._next += 1
        return token

    def _take(self, *symbols: str) -> _Token | None:
        """The next token if it is one of symbols."""
        token = self._peek()
        if token.kind == "symbol" and token.text in symbols:
            return self._advance()
        return None

    def _close(self, opening: _Token) -> None:
        if self._take(")"):
            return
        token = self._peek()
        if token.kind == "end":
            raise _Unreadable(
                opening.position,
                Message("formula_bracket_not_closed", "This bracket is never closed"),
            )
        raise self._unexpected(token)

    def _enter(self, token: _Token) -> None:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise _Unreadable(
                token.position,
                Message(
                    "formula_too_deep",
                    "A formula can be at most {most} levels deep",
                    most=MAX_DEPTH,
                ),
            )

    def _leave(self) -> None:
        self._depth -= 1

    def _refuse(self, token: _Token, told: Message) -> None:
        if len(self.problems) == MAX_PROBLEMS - 1:
            raise _Unreadable(token.position, told)
        self.problems.append(FormulaProblem(token.position, told))

    def _unexpected(self, token: _Token) -> _Unreadable:
        if token.kind == "end":
            return _Unreadable(
                token.position,
                Message("formula_ends_too_soon", "Something is missing at the end"),
            )
        after_a_value = self._next > 0 and token is self._peek()
        if after_a_value and token.kind != "symbol":
            return _Unreadable(
                token.position,
                Message(
                    "formula_operator_missing",
                    "An operator is missing before '{text}'",
                    text=_short(token.text),
                ),
            )
        return _Unreadable(
            token.position,
            Message(
                "formula_symbol_not_here", "'{text}' can't be here", text=token.text
            ),
        )


def _short(name: str) -> str:
    return name if len(name) <= 32 else f"{name[:32]}..."


def _alike(name: str, known: Collection[str]) -> str | None:
    return next(iter(get_close_matches(name[:32], known, n=1)), None)


def _no_such_name(name: str, known: Collection[str]) -> Message:
    if (alike := _alike(name, known)) is None:
        return Message(
            "formula_name_unknown", "There is no name '{name}'", name=_short(name)
        )
    return Message(
        "formula_name_misspelt",
        "There is no name '{name}'. Did you mean {alike}?",
        name=_short(name),
        alike=alike,
    )


def _no_such_function(name: str) -> Message:
    if (alike := _alike(name, FUNCTIONS)) is None:
        return Message(
            "formula_function_unknown",
            "There is no function '{name}'",
            name=_short(name),
        )
    return Message(
        "formula_function_misspelt",
        "There is no function '{name}'. Did you mean {alike}?",
        name=_short(name),
        alike=alike,
    )


def _wrong_count(name: str, function: Operation, sent: int) -> Message:
    if function.least < function.most:
        return Message(
            "formula_function_takes_between",
            "{function} takes {least} to {most} values, not {sent}",
            function=name,
            least=function.least,
            most=function.most,
            sent=sent,
        )
    if function.least == 1:
        return Message(
            "formula_function_takes_one",
            "{function} takes 1 value, not {sent}",
            function=name,
            sent=sent,
        )
    return Message(
        "formula_function_takes_several",
        "{function} takes {count} values, not {sent}",
        function=name,
        count=function.least,
        sent=sent,
    )


def parse_formula(text: str, names: Collection[str]) -> Formula:
    """Read a formula that may use names, besides pi and the functions. Raises
    FormulaRefused, with every problem found."""
    if len(text) > MAX_LENGTH:
        raise FormulaRefused(
            [
                FormulaProblem(
                    MAX_LENGTH,
                    Message(
                        "formula_too_long",
                        "A formula can have at most {most} characters",
                        most=MAX_LENGTH,
                    ),
                )
            ]
        )
    problems: list[FormulaProblem] = []
    try:
        parser = _Parser(text, names)
        problems = parser.problems
        tree = parser.whole()
    except _Unreadable as stop:
        raise FormulaRefused([*problems, stop.problem]) from None
    if problems:
        raise FormulaRefused(problems)
    return Formula(text, tree, parser.names)
