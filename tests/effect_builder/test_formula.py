import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.effect_builder.formula import (
    MAX_DEPTH,
    MAX_LENGTH,
    MAX_PROBLEMS,
    MAX_STEPS,
    FormulaProblem,
    FormulaRefused,
    Numbers,
    parse_formula,
)

NAMES = ("x", "y", "t", "bass")


def _numbers(*values: float) -> NDArray[np.float32]:
    return np.array(values, dtype=np.float32)


def _result(
    text: str,
    lowest: float = -1e6,
    highest: float = 1e6,
    **values: Numbers,
) -> Numbers:
    return parse_formula(text, values).value(values, lowest, highest)


def _refused(text: str) -> tuple[FormulaProblem, ...]:
    with pytest.raises(FormulaRefused) as refused:
        parse_formula(text, NAMES)
    return refused.value.problems


def _problems(text: str) -> list[tuple[int, str]]:
    return [(problem.position, problem.told.key) for problem in _refused(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("7 - 2 - 1", 4),
        ("8 / 4 / 2", 1),
        ("-2 ** 2", -4),
        ("2 ** 3 ** 2", 512),
        ("2 ** -1", 0.5),
        ("--3", 3),
        ("+3", 3),
        ("7 % 4", 3),
        ("-1 % 4", 3),
        (".5 + 1. + 1e2 + 2.5E-1", 101.75),
        ("1 < 2", 1),
        ("2 < 1", 0),
        ("2 <= 2", 1),
        ("2 > 2", 0),
        ("2 >= 2", 1),
        ("1 + 1 > 1", 1),
        ("pi", np.pi),
    ],
)
def test_operators(text: str, expected: float) -> None:
    assert _result(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("abs(-2)", 2),
        ("min(3, 1, 2)", 1),
        ("max(3, 1, 2)", 3),
        ("clamp(5, 0, 1)", 1),
        ("clamp(-5, 0, 1)", 0),
        ("clamp(5, 3, 1)", 1),
        ("min(0 / 0, 1)", 0),
        ("max(0 / 0, 1)", 0),
        ("floor(-1.5)", -2),
        ("fract(-1.25)", 0.75),
        ("sqrt(9)", 3),
        ("exp(1)", np.e),
        ("sin(pi / 2)", 1),
        ("cos(pi)", -1),
        ("wave(0)", 0),
        ("wave(0.25)", 0.5),
        ("wave(7.5)", 1),
        ("tri(0)", 0),
        ("tri(0.25)", 0.5),
        ("tri(-0.5)", 1),
        ("step(2, 1.9)", 0),
        ("step(2, 2)", 1),
        ("smoothstep(1, 3, 0)", 0),
        ("smoothstep(1, 3, 1.5)", 0.15625),
        ("smoothstep(1, 3, 9)", 1),
        ("mix(10, 20, 0.25)", 12.5),
        ("where(1 < 2, 10, 20)", 10),
        ("where(0, 10, 20)", 20),
        ("where(-1, 10, 20)", 10),
    ],
)
def test_functions(text: str, expected: float) -> None:
    assert _result(text) == pytest.approx(expected, abs=1e-6)


def test_a_result_per_pixel_is_float32() -> None:
    columns = _numbers(0, 0.5, 1).reshape(1, 3)
    rows = _numbers(0, 1).reshape(2, 1)

    result = _result("bass * (x + y)", x=columns, y=rows, bass=np.float32(0.5))

    assert result.dtype == np.float32
    np.testing.assert_array_equal(result, [[0, 0.25, 0.5], [0.5, 0.75, 1]])


def test_a_result_for_the_whole_light_is_one_number() -> None:
    result = _result("0.5 * bass", bass=np.float32(0.5))
    assert result.shape == ()
    assert result.dtype == np.float32


def test_the_values_it_is_given_stay_as_they_are() -> None:
    columns = _numbers(-1, 2)
    result = _result("x", 0, 1, x=columns)
    np.testing.assert_array_equal(result, [0, 1])
    np.testing.assert_array_equal(columns, [-1, 2])


def test_a_result_is_kept_in_the_range() -> None:
    result = _result("x", 0, 1, x=_numbers(-5, 0.5, 5))
    np.testing.assert_array_equal(result, _numbers(0, 0.5, 1))


@pytest.mark.parametrize("text", ["0 / 0", "sqrt(-1)", "(-2) ** 0.5", "0 * (1 / 0)"])
def test_where_there_is_no_result_it_is_0(text: str) -> None:
    assert _result(text, -1, 1) == 0


def test_where_there_is_no_result_and_0_is_out_of_range_it_is_the_nearest() -> None:
    result = _result("x / x", 0.25, 4, x=_numbers(0, 2))
    np.testing.assert_array_equal(result, _numbers(0.25, 1))
    assert _result("0 / 0", -4, -2) == -2


def test_what_grows_without_end_is_the_highest() -> None:
    assert _result("exp(1000)", 0, 1) == 1
    assert _result("1 / 0", 0, 1) == 1
    assert _result("-1 / 0", 0, 1) == 0
    assert _result("10 ** 16 ** 16 ** 16", 0, 1) == 1


def test_an_exponent_that_is_worked_out_has_a_limit() -> None:
    assert _result("2 ** t", t=np.float32(1000)) == _result("2 ** 16")
    assert _result("2 ** t", t=np.float32(-1000)) == _result("2 ** -16")
    assert _result("2 ** x", x=_numbers(1000)) == pytest.approx(2**16)
    assert _result("2 ** x", x=_numbers(-1000)) == pytest.approx(2**-16)


@pytest.mark.parametrize("exponent", [-16, -3, -1, 0, 1, 2, 3, 7, 16])
def test_a_whole_power_keeps_the_sign(exponent: int) -> None:
    base = _numbers(-1.5, -0.5, 0.5, 1.5)
    result = _result("x ** t", x=base, t=np.float32(exponent))
    np.testing.assert_allclose(result, base.astype(float) ** exponent, rtol=1e-5)


@pytest.mark.parametrize("exponent", [-15.5, -0.5, 0.25, 1.7, 15.5])
def test_a_power_that_is_not_whole(exponent: float) -> None:
    base = _numbers(0.5, 1, 1.5)
    result = _result("x ** t", x=base, t=np.float32(exponent))
    np.testing.assert_allclose(result, base.astype(float) ** exponent, rtol=1e-4)
    assert _result("(-2) ** t", t=np.float32(exponent)) == 0


def test_anything_to_the_power_of_0_is_1() -> None:
    bases = _numbers(0, 2, -2)
    for exponent in (np.float32(0), _numbers(0, 0, 0)):
        np.testing.assert_array_equal(_result("x ** y", x=bases, y=exponent), 1)


def test_no_power_is_left_to_numpy(monkeypatch: pytest.MonkeyPatch) -> None:
    """np.power takes 30 times as long when its results leave the range of
    float32."""

    def fail(*_arguments: object) -> None:
        pytest.fail("np.power was used")

    monkeypatch.setattr(np, "power", fail)
    assert np.all(_result("x ** y", x=_numbers(3, 2), y=_numbers(2, 0.5)) > 1)
    assert _result("x ** 2", x=np.float32(3)) == 9
    assert _result("2 ** 0.5") > 1


def test_a_power_that_differs_per_pixel() -> None:
    result = _result("x ** y", x=_numbers(2, 3, 4), y=_numbers(1, 2, 0.5))
    np.testing.assert_allclose(result, [2, 9, 2], rtol=1e-5)


def test_no_result_makes_numpy_complain() -> None:
    with np.errstate(all="raise"):
        assert _result("sqrt(-1) + 1 / 0 + exp(999)", 0, 1) == 0


def test_a_formula_knows_the_names_it_uses() -> None:
    formula = parse_formula("0.5 + bass * x + x + pi", NAMES)
    assert formula.names == {"bass": 6, "x": 13}


@pytest.mark.parametrize(
    ("text", "position", "key", "values"),
    [
        ("", 0, "formula_empty", {}),
        ("  ", 0, "formula_empty", {}),
        ("x +", 3, "formula_ends_too_soon", {}),
        ("* x", 0, "formula_symbol_not_here", {"text": "*"}),
        ("(x", 0, "formula_bracket_not_closed", {}),
        ("sin(x", 3, "formula_bracket_not_closed", {}),
        ("x)", 1, "formula_symbol_not_here", {"text": ")"}),
        ("max(1, )", 7, "formula_symbol_not_here", {"text": ")"}),
        ("2x", 1, "formula_operator_missing", {"text": "x"}),
        ("x 2", 2, "formula_operator_missing", {"text": "2"}),
        ("x(2)", 0, "formula_value_is_no_function", {"name": "x"}),
        ("pi(2)", 0, "formula_value_is_no_function", {"name": "pi"}),
        ("sin + 1", 0, "formula_brackets_missing", {"function": "sin"}),
        ("bas", 0, "formula_name_misspelt", {"name": "bas", "alike": "bass"}),
        (
            "1 + flor(x)",
            4,
            "formula_function_misspelt",
            {"name": "flor", "alike": "floor"},
        ),
        ("zzz", 0, "formula_name_unknown", {"name": "zzz"}),
        ("z" * 40, 0, "formula_name_unknown", {"name": f"{'z' * 32}..."}),
        ("sin()", 0, "formula_function_takes_one", {"function": "sin", "sent": 0}),
        (
            "min(x)",
            0,
            "formula_function_takes_between",
            {"function": "min", "least": 2, "most": 8, "sent": 1},
        ),
        (
            "clamp(x, 0)",
            0,
            "formula_function_takes_several",
            {"function": "clamp", "count": 3, "sent": 2},
        ),
        ("9e99", 0, "formula_number_too_large", {"most": 1_000_000}),
        ("2 ** 17", 2, "formula_exponent_too_large", {"most": 16}),
        ("2 ** -17", 2, "formula_exponent_too_large", {"most": 16}),
        ("x ^ 2", 2, "formula_with_caret", {}),
        ("bass.real", 4, "formula_character_not_allowed", {"character": "."}),
        ("x[0]", 1, "formula_character_not_allowed", {"character": "["}),
        ("ｘ", 0, "formula_character_not_allowed", {"character": "ｘ"}),
        ("２", 0, "formula_character_not_allowed", {"character": "２"}),
        ("0 < x < 1", 6, "formula_compares_three", {}),
    ],
)
def test_what_is_wrong_and_where(
    text: str, position: int, key: str, values: dict[str, object]
) -> None:
    [problem] = _refused(text)
    assert (problem.position, problem.told.key) == (position, key)
    assert problem.told.values == values


def test_wrong_names_and_numbers_are_found_at_once() -> None:
    positions = [position for position, _key in _problems("bas + 1e9 + sin(1, 2)")]
    assert positions == [0, 6, 12]


def test_wrong_names_are_told_beside_what_can_not_be_read() -> None:
    assert [position for position, _key in _problems("bas + (x")] == [0, 6]


def test_problems_come_in_the_order_of_the_text() -> None:
    assert [position for position, _key in _problems("sin(bas, 1)")] == [0, 4]


def test_only_the_first_problems_are_told() -> None:
    problems = _problems("+".join(["bas"] * 50))
    assert [position for position, _key in problems] == [
        4 * index for index in range(MAX_PROBLEMS)
    ]


def test_the_length_has_a_limit() -> None:
    parse_formula("x".rjust(MAX_LENGTH), NAMES)
    assert _problems("x".rjust(MAX_LENGTH + 1)) == [(MAX_LENGTH, "formula_too_long")]


def test_the_steps_have_a_limit() -> None:
    parse_formula("x" + "+x" * MAX_STEPS, NAMES)
    assert _problems("x" + "+x" * (MAX_STEPS + 1)) == [
        (1 + 2 * MAX_STEPS, "formula_too_many_steps")
    ]


@pytest.mark.parametrize(
    ("opening", "closing"), [("(", ")"), ("abs(", ")"), ("-", ""), ("1**", "")]
)
def test_the_depth_has_a_limit(opening: str, closing: str) -> None:
    def nested(levels: int) -> str:
        return opening * levels + "x" + closing * levels

    parse_formula(nested(MAX_DEPTH), NAMES)
    [(_position, key)] = _problems(nested(MAX_DEPTH + 1))
    assert key == "formula_too_deep"


@pytest.mark.parametrize("part", ["(x)", "abs(x)", "-x", "x ** 2"])
def test_brackets_beside_each_other_are_not_deep(part: str) -> None:
    parse_formula(" + ".join([part] * (MAX_DEPTH + 10)), NAMES)
