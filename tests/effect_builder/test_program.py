import itertools
import random

import numpy as np
import pytest

from ledfx.effect_builder.cost import estimate_cost
from ledfx.effect_builder.description import palette_ids, read_description
from ledfx.effect_builder.drawing import DRAWERS, WavesDrawer
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats, Grid
from ledfx.effect_builder.node_types import NODE_TYPES
from ledfx.effect_builder.program import (
    TIME_STARTS_AGAIN_AFTER,
    Memory,
    NodeFailed,
    Program,
    compile_program,
)
from ledfx.effect_builder.sources import SourceName

Json = dict[str, object]

STRIP = Grid(1, 100)
PALETTE = {
    "grd_0000000001": "linear-gradient(90deg, #ff0000 0%, #00ff00 50%, #0000ff 100%)",
    "grd_0000000004": "linear-gradient(90deg, #000040 0%, #00ffff 100%)",
}
BLACK_TO_WHITE = "linear-gradient(90deg, #000000 0%, #ffffff 100%)"


def _hears(
    levels: dict[SourceName, float] | None = None,
    hits: dict[SourceName, int] | None = None,
) -> Signals:
    return Signals(levels or {}, hits or {}, np.zeros(24, np.float32))


SILENCE = _hears()


def _node(node_id: str, node_type: str = "solid", **parts: object) -> Json:
    return {"id": node_id, "type": node_type, **parts}


def _program(*nodes: Json, output: str | None = "a", grid: Grid = STRIP) -> Program:
    document: Json = {"version": 1, "nodes": list(nodes), "output": output}
    return compile_program(read_description(document), grid, PALETTE)


def _light(brightness: object) -> Program:
    """A white light, to read a setting from."""
    return _program(_node("a", params={"brightness": brightness}))


def _follow(source: str, **settings: object) -> Json:
    return {"follow": source, "from": 0, "to": 1, **settings}


def _levels(
    program: Program, frames: list[Signals], passed: float = 0.1
) -> list[float]:
    memory = Memory()
    return [float(program.draw(memory, passed, signals)[0, 0, 0]) for signals in frames]


# ---- a frame ---------------------------------------------------------------


def test_a_frame_has_a_color_for_every_pixel() -> None:
    program = _program(_node("a", params={"color": "#ff8000"}), grid=Grid(3, 4))
    frame = program.draw(Memory(), 0.01, SILENCE)
    assert frame.shape == (3, 4, 3)
    assert frame.dtype == np.float32
    np.testing.assert_allclose(frame[2, 3], [1, 128 / 255, 0])
    frame[:] = 0  # it is the caller's
    assert program.draw(Memory(), 0.01, SILENCE).any()


def test_without_an_output_it_is_dark() -> None:
    frame = _program(output=None).draw(Memory(), 0.01, SILENCE)
    assert frame.shape == (1, 100, 3)
    assert not frame.any()


def test_white_over_added_white_is_white() -> None:
    half: Json = {"opacity": 0.5}
    program = _program(
        _node("white"),
        _node("h", "layer", inputs={"image": "white"}, params=half),
        _node(
            "s",
            "layer",
            inputs={"image": "white", "below": "h"},
            params={"mode": "add", **half},
        ),
        _node("a", "layer", inputs={"image": "s", "below": "white"}),
    )
    np.testing.assert_array_equal(program.draw(Memory(), 0.01, SILENCE), 1)


def test_layers_are_drawn_from_the_lowest() -> None:
    program = _program(
        _node(
            "a",
            "layer",
            inputs={"image": "red", "below": "low"},
            params={"opacity": 0.5},
        ),
        _node("low", "layer", inputs={"image": "blue"}),
        _node("red", params={"color": "#ff0000"}),
        _node("blue", params={"color": "#0000ff"}),
    )
    frame = program.draw(Memory(), 0.01, SILENCE)
    np.testing.assert_allclose(frame[0, 0], [0.5, 0, 0.5])


# ---- settings that follow --------------------------------------------------


def test_a_level_rises_at_once_and_takes_its_time_to_fall() -> None:
    program = _light(_follow("bass", **{"from": 0.2, "to": 0.8}))
    loud, quiet = _hears({"bass": 1}), _hears({"bass": 0})
    levels = _levels(program, [quiet, loud, quiet, quiet, quiet])
    assert levels[:2] == pytest.approx([0.2, 0.8])
    # 95 % of the way after 200 ms.
    assert levels[3] == pytest.approx(0.2 + 0.6 * 0.05, abs=0.001)
    assert levels[4] < levels[3]


def test_from_can_be_larger_than_to() -> None:
    program = _light(_follow("volume", **{"from": 1, "to": 0}))
    assert _levels(program, [_hears({"volume": 0.25})]) == [0.75]


def test_its_own_times_count() -> None:
    program = _light(_follow("bass", rise_ms=400, fall_ms=0))
    loud, quiet = _hears({"bass": 1}), _hears({"bass": 0})
    levels = _levels(program, [loud, loud, loud, loud, quiet])
    assert levels[3] == pytest.approx(0.95, abs=0.001)
    assert levels[4] == 0


def test_a_hit_shows_without_any_setting() -> None:
    program = _light(_follow("kick"))
    counts = [_hears(hits={"kick": count}) for count in (7, 7, 8, 8, 8, 8, 8)]
    levels = _levels(program, counts)
    assert levels[:3] == [0, 0, 1]
    assert levels[5] == pytest.approx(0.05, abs=0.001)


def test_a_hit_that_rises_comes_all_the_way_up() -> None:
    program = _light(_follow("kick", rise_ms=300, fall_ms=300))
    counts = [_hears(hits={"kick": count}) for count in (0, 1, 1, 1, 1, 1)]
    levels = _levels(program, counts)
    assert levels[:4] == sorted(levels[:4])
    assert levels[3] == pytest.approx(0.95, abs=0.001)
    assert levels[4] < levels[3]


def test_a_new_audio_source_that_counts_from_0_sets_nothing_off() -> None:
    program = _light(_follow("kick"))
    counts = [_hears(hits={"kick": count}) for count in (50, 0, 0, 1)]
    assert _levels(program, counts) == [0, 0, 0, 1]


def test_a_hit_that_was_not_counted_before_sets_nothing_off() -> None:
    """As when a changed effect starts to follow the kick."""
    program = _light(_follow("kick"))
    frames = [_hears(hits={"snare": 3}), _hears(hits={"snare": 3, "kick": 40})]
    assert _levels(program, frames) == [0, 0]


def test_a_hit_ends_after_a_while() -> None:
    program = _light(_follow("kick"))
    before, after = _hears(hits={"kick": 1}), _hears(hits={"kick": 2})
    levels = _levels(program, [before, *[after] * 20])
    assert levels[1] == 1
    assert levels[-1] == 0


@pytest.mark.parametrize("source", ["bass", "kick"])
def test_following_does_not_depend_on_the_frame_rate(source: str) -> None:
    program = _light(_follow(source, rise_ms=50, fall_ms=700))
    before = _hears({"bass": 1}, {"kick": 0})
    after = _hears({"bass": 0}, {"kick": 1})
    ends: list[float] = []
    for frames in (50, 200):
        signals = [before] * frames + [after] * frames
        ends.append(_levels(program, signals, passed=0.5 / frames)[-1])
    assert ends[0] == pytest.approx(ends[1], abs=0.03)
    assert 0.05 < ends[0] < 0.3


# ---- formulas --------------------------------------------------------------


def test_a_formula_knows_the_place_the_time_and_the_sound() -> None:
    program = _light({"formula": "x * bass + where(t > 0.25, 0.1, 0) + 0.2 * kick"})
    memory = Memory()
    quiet = _hears({"bass": 0.5}, {"kick": 0})
    first = program.draw(memory, 0.2, quiet)
    np.testing.assert_allclose(first[0, :, 0], STRIP.x[0] / 2, rtol=1e-6)
    second = program.draw(memory, 0.2, _hears({"bass": 0.5}, {"kick": 1}))
    np.testing.assert_allclose(second[0, :, 0], STRIP.x[0] / 2 + 0.3, rtol=1e-6)


def test_a_formula_takes_the_usual_time_beside_a_setting_with_its_own() -> None:
    program = _program(
        _node(
            "a", "layer", inputs={"image": "b"}, params={"opacity": {"formula": "bass"}}
        ),
        _node("b", params={"brightness": _follow("bass", rise_ms=9000)}),
    )
    frame = program.draw(Memory(), 0.1, _hears({"bass": 1}))
    share = 1 - np.exp(-3 * 100 / 9000)
    assert frame[0, 0, 0] == pytest.approx(share, rel=1e-3)


def test_a_formula_stays_in_the_range_of_its_setting() -> None:
    assert _levels(_light({"formula": "100"}), [SILENCE]) == [1]
    assert _levels(_light({"formula": "0 / 0"}), [SILENCE]) == [0]
    narrow = _program(_node("a", "waves", params={"width": {"formula": "0"}}))
    assert np.isfinite(narrow.draw(Memory(), 0.01, SILENCE)).all()


def test_the_time_starts_again() -> None:
    memory = Memory(seconds=TIME_STARTS_AGAIN_AFTER - 0.05)
    _light({"formula": "t"}).draw(memory, 0.1, SILENCE)
    assert memory.seconds == pytest.approx(0.05)


# ---- a changed effect ------------------------------------------------------


def _waves(**params: object) -> Json:
    settings = {"gradient": BLACK_TO_WHITE, "speed": 0.3, **params}
    return _node("a", "waves", params=settings)


def test_a_change_goes_on_where_it_was() -> None:
    memory, unchanged = Memory(), Memory()
    before, after = _program(_waves()), _program(_waves(depth=0.9))
    for _ in range(10):
        before.draw(memory, 0.05, SILENCE)
        last = before.draw(unchanged, 0.05, SILENCE)
    changed = after.draw(memory, 0.0, SILENCE)
    assert np.abs(changed - last).max() < 0.11
    assert memory.seconds == pytest.approx(0.5)
    waves = memory.drawers["a"]
    assert isinstance(waves, WavesDrawer)
    assert waves.moved == pytest.approx(0.15)


def test_a_followed_level_goes_on_too() -> None:
    memory = Memory()
    _light(_follow("bass")).draw(memory, 0.1, _hears({"bass": 1}))
    other = _light(_follow("bass", to=0.5))
    level = other.draw(memory, 0.0, _hears({"bass": 0}))[0, 0, 0]
    assert level == pytest.approx(0.5)


@pytest.mark.parametrize("source", ["bass", "kick"])
def test_a_level_goes_on_when_its_times_change(source: str) -> None:
    memory = Memory()
    slow, slower = (_light(_follow(source, fall_ms=ms)) for ms in (500, 5000))
    slow.draw(memory, 0.1, _hears({"bass": 1}, {"kick": 0}))
    slow.draw(memory, 0.1, _hears({"bass": 1}, {"kick": 1}))
    quiet = _hears({"bass": 0}, {"kick": 1})
    before = slow.draw(memory, 0.1, quiet)[0, 0, 0]
    assert 0.5 < before < 0.6
    after = slower.draw(memory, 0.0, quiet)[0, 0, 0]
    assert after == pytest.approx(before)


@pytest.mark.parametrize("others", [(0, 500), (500, 500), (5000, 600)])
def test_each_setting_goes_on_from_its_own_level(others: tuple[float, float]) -> None:
    """Where several follow the same source, and one gets new times."""

    def opacity_falls_in(fall_ms: float) -> Program:
        nodes = [
            _node(f"other{index}", params={"brightness": _follow("bass", fall_ms=ms)})
            for index, ms in enumerate(others)
        ]
        return _program(
            _node(
                "a",
                "layer",
                inputs={"image": "white", "below": "low"},
                params={"opacity": _follow("bass", fall_ms=fall_ms), "mode": "add"},
            ),
            _node("white"),
            _node("low", "layer", inputs={"image": "other0", "below": "other1"}),
            *nodes,
        )

    memory = Memory()
    before, after = opacity_falls_in(500), opacity_falls_in(600)
    before.draw(memory, 0.1, _hears({"bass": 1}))
    before.draw(memory, 0.1, _hears({"bass": 0}))
    levels = {
        response.fall_ms: level.value for response, level in memory.levels.items()
    }
    after.draw(memory, 0.0, _hears({"bass": 0}))
    now = {response.fall_ms: level.value for response, level in memory.levels.items()}
    # One that was there already stays as it was.
    assert now[600] == levels.get(600, levels[500])
    for fall_ms in others:
        assert now[fall_ms] == levels[fall_ms]


def test_a_setting_with_another_source_starts_fresh() -> None:
    memory = Memory()
    _light(_follow("bass")).draw(memory, 0.1, _hears({"bass": 1}))
    frame = _light(_follow("mids")).draw(memory, 0.0, SILENCE)
    assert not frame.any()


def test_a_node_of_another_type_starts_fresh() -> None:
    memory = Memory()
    _program(_waves()).draw(memory, 0.1, SILENCE)
    _program(_node("a", "bars")).draw(memory, 0.1, SILENCE)
    assert isinstance(memory.drawers["a"], DRAWERS["bars"])
    _light(1).draw(memory, 0.1, SILENCE)
    assert set(memory.drawers) == {"a"}


def test_what_is_gone_is_forgotten() -> None:
    memory = Memory()
    layer = _node("a", "layer", inputs={"image": "b"})
    following = _node("b", params={"brightness": _follow("bass")})
    _program(layer, following).draw(memory, 0.1, SILENCE)
    assert set(memory.drawers) == {"a", "b"}
    assert len(memory.levels) == 1
    _light(1).draw(memory, 0.1, SILENCE)
    assert set(memory.drawers) == {"a"}
    assert not memory.levels


def test_a_trial_frame_leaves_the_running_effect_alone() -> None:
    params: Json = {
        "rate": 2,
        "gradient": BLACK_TO_WHITE,
        "brightness": _follow("bass"),
    }
    program = _program(_node("a", "sparks", params=params))
    memory = Memory()
    program.draw(memory, 0.1, _hears({"bass": 1}))
    twin = memory.copy()
    trial = program.draw(memory.copy(), 0.1, SILENCE)
    np.testing.assert_array_equal(program.draw(memory, 0.1, SILENCE), trial)
    np.testing.assert_array_equal(program.draw(twin, 0.1, SILENCE), trial)


def test_another_shape_goes_on_with_the_same_memory() -> None:
    nodes = [
        _node("a", "layer", inputs={"image": "s", "below": "p"}),
        _node("s", "sparks", params={"rate": 5}),
        _node("p", "spectrum"),
    ]
    memory = Memory()
    for grid in (STRIP, Grid(8, 8), Grid(1, 7), STRIP):
        frame = _program(*nodes, grid=grid).draw(memory, 0.1, SILENCE)
        assert frame.shape == (grid.rows, grid.columns, 3)


# ---- what is left out ------------------------------------------------------


def test_a_hidden_layer_costs_nothing_and_keeps_its_place() -> None:
    def nodes(hidden: bool) -> list[Json]:
        inputs = {"image": "wavy", "below": "low", "mask": "edge"}
        return [
            _node("wavy", "layer", inputs={"image": "wave"}),
            _node("a", "layer", inputs=inputs, params={"hidden": hidden}),
            {**_waves(), "id": "wave"},
            _node("edge", "shape"),
            _node("low", "layer", inputs={"image": "blue"}),
            _node("blue", params={"color": "#0000ff"}),
        ]

    shown, hidden = _program(*nodes(False)), _program(*nodes(True))
    assert {node.id for node in hidden.nodes} == {"a", "low", "blue"}
    memory = Memory()
    shown.draw(memory, 0.1, SILENCE)
    wave = memory.drawers["wave"]
    np.testing.assert_array_equal(
        hidden.draw(memory, 0.1, SILENCE)[0, 0], np.array([0, 0, 1], np.float32)
    )
    shown.draw(memory, 0.1, SILENCE)
    assert memory.drawers["wave"] is wave


def test_a_hidden_layer_works_nothing_out() -> None:
    def opacity(value: object, hidden: bool) -> Program:
        params: Json = {"opacity": value, "hidden": hidden}
        return _program(
            _node("a", "layer", inputs={"image": "b", "below": "c"}, params=params),
            _node("b"),
            _node("c", "layer", inputs={"image": "b"}),
            grid=Grid(64, 64),
        )

    formula = {"formula": "sin(x * y) * bass"}
    assert opacity(formula, hidden=False).sources == {"bass"}
    for value in (formula, _follow("bass")):
        hidden = opacity(value, hidden=True)
        assert not hidden.sources
        assert estimate_cost(hidden).total == estimate_cost(opacity(1, True)).total
        hidden.draw(Memory(), 0.1, SILENCE)


def test_it_says_what_it_hears() -> None:
    program = _program(
        _node("a", "layer", inputs={"image": "b", "mask": "c"}),
        _node(
            "b",
            "sparks",
            params={"on": "snare", "rate": _follow("mids", fall_ms=5)},
        ),
        _node("c", "spectrum", params={"brightness": {"formula": "beat"}}),
        _node("spare", params={"brightness": _follow("bass")}),
    )
    assert program.sources == {"snare", "mids", "beat"}
    assert program.hears_spectrum
    assert not _light(1).sources
    assert not _light(1).hears_spectrum


def test_color_steps_hear_the_beat() -> None:
    program = _program(_node("a", "steps", params={"gradient": BLACK_TO_WHITE}))
    assert program.sources == {"bar"}
    memory = Memory()
    colors = [
        float(program.draw(memory, 0.5, _hears({"bar": bar}))[0, 0, 0])
        for bar in (0.1, 0.2, 0.3)
    ]
    assert colors[0] == colors[1] < colors[2]


def test_the_palette_ids_that_it_uses() -> None:
    document: Json = {
        "version": 1,
        "nodes": [
            _node("a", "layer", inputs={"image": "b", "mask": "c"}),
            _node("b", params={"color": "col_abcdefghjk"}),
            _node("c", "waves"),
            _node("spare", "bars"),
        ],
        "output": "a",
    }
    ids = palette_ids(read_description(document))
    assert ids == {"col_abcdefghjk", "grd_0000000004"}


# ---- failing ---------------------------------------------------------------


def test_a_failure_says_which_node(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_arguments: object) -> None:
        raise ZeroDivisionError

    monkeypatch.setattr(DRAWERS["shape"], "draw", fail)
    program = _program(
        _node("a", "layer", inputs={"image": "b", "mask": "edge"}),
        _node("b"),
        _node("edge", "shape"),
    )
    with pytest.raises(NodeFailed) as failed:
        program.draw(Memory(), 0.1, SILENCE)
    assert failed.value.node_id == "edge"
    assert isinstance(failed.value.__cause__, ZeroDivisionError)


def test_a_failed_frame_uses_up_no_time_and_no_hit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """So the program before can draw the same frame in its place."""
    memory = Memory()
    good = _program(_node("a", params={"brightness": _follow("kick")}), _node("b"))
    good.draw(memory, 0.1, _hears(hits={"kick": 1}))
    twin = memory.copy()

    def fail(*_arguments: object) -> None:
        raise ZeroDivisionError

    monkeypatch.setattr(DRAWERS["shape"], "draw", fail)
    bad = _program(_node("a", "shape"))
    kick = _hears(hits={"kick": 2})
    with pytest.raises(NodeFailed):
        bad.draw(memory, 0.1, kick)
    assert memory == twin
    assert good.draw(memory, 0.1, kick)[0, 0, 0] == 1


def test_a_program_keeps_its_colors() -> None:
    palette = {"col_abcdefghjk": "#ff0000"}
    document: Json = {
        "version": 1,
        "nodes": [_node("a", params={"color": "col_abcdefghjk"})],
        "output": "a",
    }
    program = compile_program(read_description(document), STRIP, palette)
    palette["col_abcdefghjk"] = "#00ff00"
    frame = program.draw(Memory(), 0.1, SILENCE)
    np.testing.assert_array_equal(frame[0, 0], [1, 0, 0])


# ---- the cost --------------------------------------------------------------


def _ms(formula: str, grid: Grid) -> float:
    params: Json = {"brightness": {"formula": formula}}
    return estimate_cost(_program(_node("a", params=params), grid=grid)).total


def test_the_cost_grows_with_the_light_and_the_steps() -> None:
    small, large = Grid(16, 16), Grid(256, 256)
    assert _ms("x * y", large) > 10 * _ms("x * y", small)
    assert _ms("sin(x * y)", large) > _ms("x * y", large) + 0.2
    assert _ms("max(x * y, 1, 2, 3)", large) > _ms("max(x * y, 1)", large)
    # One row, until x and y meet.
    assert _ms("sin(sin(x))", large) < _ms("sin(x * y)", large)
    assert _ms("sin(bass)", large) < _ms("sin(x)", large)


def test_the_cost_names_the_dearest_node() -> None:
    dear: Json = {"brightness": {"formula": "+".join(["sin(x * y)"] * 20)}}
    program = _program(
        _node("a", "layer", inputs={"image": "b", "below": "c"}),
        _node("b", params=dear),
        _node("c", "noise"),
        grid=Grid(64, 64),
    )
    cost = estimate_cost(program)
    assert cost.dearest_node == "b"
    assert cost.total == pytest.approx(sum(cost.by_node.values()))
    assert set(cost.by_node) == {"a", "b", "c"}


def test_nothing_costs_nothing() -> None:
    cost = estimate_cost(_program(output=None))
    assert cost.total == 0
    assert cost.dearest_node is None


def test_every_type_has_a_cost() -> None:
    # What an effect of LedFx takes is only known once it runs.
    for node_type in NODE_TYPES.keys() - {"effect"}:
        inputs = {"image": "b"} if node_type == "layer" else dict[str, str]()
        nodes = (_node("a", node_type, inputs=inputs), _node("b"))
        assert estimate_cost(_program(*nodes)).by_node["a"] > 0


# ---- random effects --------------------------------------------------------

_FORMULAS = ("x * y", "0 / 0", "kick - bass", "sin(t * 9) ** 3", "1e6 ** 16", "-x")


def _any_number(rng: random.Random) -> object:
    if rng.random() < 0.3:
        source = rng.choice(["bass", "beat", "kick", "pitch"])
        ends = {"from": rng.random(), "to": rng.random()}
        return {**_follow(source, rise_ms=rng.choice((0, 80))), **ends}
    if rng.random() < 0.5:
        return {"formula": rng.choice(_FORMULAS)}
    return rng.random()


def _any_effect(rng: random.Random) -> list[Json]:
    """Layers over one another, the last of them on top and called a."""
    generators = [name for name in DRAWERS if name != "layer"]
    nodes: list[Json] = []
    count = rng.randint(1, 6)
    for index in range(count):
        for part in ("image", "mask"):
            params = {"brightness": _any_number(rng)}
            node_type = rng.choice(generators)
            nodes.append(_node(f"{part}{index}", node_type, params=params))
        inputs = {"image": f"image{index}"}
        if rng.random() < 0.5:
            inputs["mask"] = f"mask{index}"
        if index:
            inputs["below"] = f"layer{rng.randrange(index)}"
            if rng.random() < 0.4:
                inputs["image"] = f"layer{rng.randrange(index)}"
        layer: Json = {
            "opacity": _any_number(rng),
            "mode": rng.choice(["normal", "add", "screen", "multiply", "lighten"]),
            "hidden": rng.random() < 0.1,
        }
        name = "a" if index == count - 1 else f"layer{index}"
        nodes.append(_node(name, "layer", inputs=inputs, params=layer))
    return nodes


def _any_signals(rng: random.Random, count: int) -> Signals:
    levels: dict[SourceName, float] = {
        "bass": rng.random(),
        "beat": rng.random(),
        "pitch": rng.random(),
    }
    spectrum: Floats = np.array([rng.random() for _ in range(24)], np.float32)
    return Signals(levels, {"kick": count}, spectrum)


@pytest.mark.parametrize("seed", range(20))
def test_any_effect_draws_proper_frames(seed: int) -> None:
    rng = random.Random(seed)
    memory = Memory()
    grids = (Grid(1, 1), STRIP, Grid(9, 5))
    for grid, _change in itertools.product(grids, range(5)):
        program = _program(*_any_effect(rng), grid=grid)
        for count in range(4):
            frame = program.draw(
                memory, rng.choice((0, 0.02)), _any_signals(rng, count)
            )
            assert frame.shape == (grid.rows, grid.columns, 3)
            assert frame.min() >= 0
            assert frame.max() <= 1 + 1e-6
