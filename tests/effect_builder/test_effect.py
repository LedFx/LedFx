"""A built effect on a light: it always draws, whatever goes wrong."""

import itertools
import math
import time
import timeit
from collections.abc import Callable, Iterator, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image as PilImage

from ledfx.configuration.fields import VirtualId
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.drawing import DRAWERS, Drawer, WavesDrawer
from ledfx.effect_builder.effect import BuiltEffect, budget_of
from ledfx.effect_builder.frame import Image, Moment
from ledfx.effect_builder.node_types import Params
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.program import NodeFailed
from ledfx.effect_builder.version import TooHeavy, Version, version_of
from ledfx.effects import Effect
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.virtuals import Virtual
from tests.test_utilities.sentences import key_of
from tests.test_utilities.virtuals_core import running_core

Json = dict[str, object]

BLACK_TO_WHITE = "linear-gradient(90deg, #000000 0%, #ffffff 100%)"
WAVES: Json = {"gradient": BLACK_TO_WHITE, "speed": 0.3}


class _Clock:
    """In place of timeit.default_timer, and of time.thread_time as nothing else
    runs beside a test's thread: it stands still until told."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    stopped = _Clock()
    monkeypatch.setattr(timeit, "default_timer", stopped)
    monkeypatch.setattr(time, "thread_time", stopped)
    return stopped


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch, clock: _Clock) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def strip(core: MagicMock) -> Virtual:
    """50 pixels."""
    return core.virtuals.get_or_raise(VirtualId("dj bird"))


@pytest.fixture
def matrix(core: MagicMock) -> Virtual:
    """4 rows of 16."""
    virtual = core.virtuals.get_or_raise(VirtualId("matrix"))
    _configure(virtual, rows=4)
    return virtual


def _configure(virtual: Virtual, **changes: object) -> None:
    virtual.replace_config(virtual.config.model_copy(update=changes))


def _node(node_id: str, node_type: str = "solid", **parts: object) -> Json:
    return {"id": node_id, "type": node_type, **parts}


def _version(core: MagicMock, *nodes: Json) -> Version:
    document: Json = {"version": 1, "nodes": list(nodes), "output": nodes[0]["id"]}
    return version_of(read_description(document), core.palette)


def _light(core: MagicMock, brightness: object) -> Version:
    """White, as bright as told."""
    return _version(core, _node("a", params={"brightness": brightness}))


def _run(core: MagicMock, virtual: Virtual, version: Version) -> BuiltEffect:
    effect = BuiltEffect(core, {}, version)
    virtual.set_effect(effect, transition=False)
    return effect


def _frame(virtual: Virtual, clock: _Clock, passed: float = 1 / 60) -> np.ndarray:
    """The light's next frame, passed seconds after the one before."""
    clock.now += passed
    with virtual.lock:
        frame = virtual.assemble_frame()
    assert frame is not None
    return frame


def _audio(bass: float) -> MagicMock:
    audio = MagicMock(spec=AudioAnalysisSource)
    audio.beat_power.return_value = bass
    audio.bass_power.return_value = 0.0
    return audio


def _hear(effect: BuiltEffect, audio: MagicMock) -> None:
    with effect.lock:
        effect.audio_data_updated(audio)


# ---- on a light ------------------------------------------------------------


def test_it_runs_on_a_strip(core: MagicMock, strip: Virtual, clock: _Clock) -> None:
    _run(core, strip, _version(core, _node("a", params={"color": "#ff8000"})))
    frame = _frame(strip, clock)
    assert frame.shape == (50, 3)
    np.testing.assert_allclose(frame, np.tile([255, 128, 0], (50, 1)), rtol=1e-6)


def test_it_knows_the_rows_of_a_matrix(
    core: MagicMock, matrix: Virtual, clock: _Clock
) -> None:
    _run(core, matrix, _light(core, {"formula": "y"}))
    rows = _frame(matrix, clock)[:, 0].reshape(4, 16)
    np.testing.assert_allclose(rows[:, 0], 255 * np.array([1, 3, 5, 7]) / 8)
    np.testing.assert_allclose(rows, np.tile(rows[:, :1], 16))


@pytest.mark.parametrize(
    ("rotate", "turn"),
    [
        (1, PilImage.Transpose.ROTATE_90),
        (2, PilImage.Transpose.ROTATE_180),
        (3, PilImage.Transpose.ROTATE_270),
    ],
)
def test_a_turned_matrix_is_turned_as_other_effects_do(
    core: MagicMock,
    matrix: Virtual,
    clock: _Clock,
    rotate: int,
    turn: PilImage.Transpose,
) -> None:
    formula = {"formula": "0.1 + 0.2 * x + 0.6 * y"}
    _configure(matrix, rotate=rotate)
    _run(core, matrix, _light(core, formula))
    turned = _frame(matrix, clock)[:, 0].reshape(4, 16)

    rows, columns = (4, 16) if rotate == 2 else (16, 4)
    x = (np.arange(columns) + 0.5) / columns
    y = (np.arange(rows)[:, np.newaxis] + 0.5) / rows
    upright = (255 * (0.1 + 0.2 * x + 0.6 * y)).astype(np.float32)
    expected = np.asarray(PilImage.fromarray(upright).transpose(turn))
    np.testing.assert_allclose(turned, expected, rtol=1e-5)


def test_a_strip_is_never_turned(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    _configure(strip, rotate=1)
    _run(core, strip, _light(core, {"formula": "x"}))
    assert np.all(np.diff(_frame(strip, clock)[:, 0]) > 0)


def test_pixels_after_the_last_full_row_are_dark(
    core: MagicMock, matrix: Virtual, clock: _Clock
) -> None:
    _configure(matrix, rows=5)
    _run(core, matrix, _light(core, 1))
    frame = _frame(matrix, clock)
    assert np.all(frame[:60] == 255)
    assert not frame[60:].any()


def test_pixels_that_are_left_over_later_go_dark(
    core: MagicMock, matrix: Virtual, clock: _Clock
) -> None:
    _run(core, matrix, _light(core, 1))
    assert np.all(_frame(matrix, clock) == 255)
    _configure(matrix, rows=5)
    assert not _frame(matrix, clock)[60:].any()


def test_a_light_that_changes_its_size_goes_on(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(core, strip, _version(core, _node("a", "waves", params=WAVES)))
    for _ in range(10):
        _frame(strip, clock, 0.1)
    waves = effect._memory.drawers["a"]
    assert isinstance(waves, WavesDrawer)
    _configure(strip, grouping=5)
    assert strip.effective_pixel_count == 10
    assert len(_frame(strip, clock, 0.1)) == 10
    assert effect._memory.drawers["a"] is waves
    assert waves.moved == pytest.approx(0.33)


def test_after_a_pause_it_goes_on_where_it_was(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(core, strip, _light(core, 1))
    _frame(strip, clock, 0.1)
    _frame(strip, clock, 3000)
    assert effect._memory.seconds == pytest.approx(0.3)


def test_it_is_no_type_that_people_can_choose(core: MagicMock) -> None:
    assert BuiltEffect not in Effect.registry().values()


def test_colors_from_the_palette(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    red = core.palette.colors.create("My red", "#ff0000").id
    _run(core, strip, _version(core, _node("a", params={"color": red})))
    np.testing.assert_array_equal(_frame(strip, clock)[0], [255, 0, 0])


def test_white_stands_in_for_a_color_that_is_gone(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(
        core, strip, _version(core, _node("a", params={"color": "col_abcdefghjk"}))
    )
    assert np.all(_frame(strip, clock) == 255)
    assert effect.failure is None


# ---- the sound -------------------------------------------------------------


def test_it_follows_the_sound_and_forgets_it_when_it_ends(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    follow = {"follow": "bass", "from": 0, "to": 1, "fall_ms": 0}
    effect = _run(core, strip, _light(core, follow))
    audio = _audio(0.5)
    _hear(effect, audio)
    assert not _frame(strip, clock).any()
    _hear(effect, audio)
    assert _frame(strip, clock)[0, 0] == pytest.approx(127.5)
    assert _frame(strip, clock, 0.9)[0, 0] == pytest.approx(127.5)
    assert not _frame(strip, clock, 0.2).any()


def test_the_spectrum_is_read_only_when_it_is_used(
    core: MagicMock, strip: Virtual, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = _run(core, strip, _light(core, 1))
    melbank = MagicMock(return_value=np.linspace(0, 1, 50))
    monkeypatch.setattr(effect, "melbank", melbank)
    _frame(strip, clock)
    _hear(effect, _audio(0))
    melbank.assert_not_called()

    effect.show(_version(core, _node("a", "spectrum", params={"gradient": "#ffffff"})))
    _frame(strip, clock)
    _hear(effect, _audio(0))
    np.testing.assert_allclose(
        _frame(strip, clock)[:, 0], 255 * np.linspace(0, 1, 50), atol=1e-3
    )


def test_the_first_hit_after_a_silence_counts(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    follow = {"follow": "kick", "from": 0, "to": 1}
    effect = _run(core, strip, _light(core, follow))
    audio = _audio(0)
    audio.kick_now.return_value = False
    _frame(strip, clock)
    _hear(effect, audio)
    _frame(strip, clock)
    audio.kick_now.return_value = True
    _hear(effect, audio)
    assert _frame(strip, clock)[0, 0] > 200
    for _ in range(20):
        _frame(strip, clock, 0.15)
    assert _frame(strip, clock)[0, 0] < 1
    _hear(effect, audio)
    assert _frame(strip, clock)[0, 0] > 200


@pytest.mark.parametrize(
    ("refresh_rate", "undrawn_s", "seen"),
    [
        (60, 0.1, True),
        (60, 0.3, False),
        (60, 60, False),
        (2, 0.6, True),  # its frames are that far apart
        (2, 60, False),
    ],
)
def test_a_hit_from_before_a_pause_does_not_flash_after_it(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    refresh_rate: int,
    undrawn_s: float,
    seen: bool,
) -> None:
    """An effect goes on hearing while its light isn't drawn."""
    strip.refresh_rate = refresh_rate
    follow = {"follow": "kick", "from": 0, "to": 1}
    effect = _run(core, strip, _light(core, follow))
    audio = _audio(0)
    _frame(strip, clock)
    audio.kick_now.return_value = False
    _hear(effect, audio)
    _frame(strip, clock)
    audio.kick_now.return_value = True
    _hear(effect, audio)
    assert bool(_frame(strip, clock, undrawn_s)[0, 0] > 200) is seen
    _hear(effect, audio)
    assert _frame(strip, clock)[0, 0] > 200


# ---- another version -------------------------------------------------------


def test_another_version_goes_on_where_the_one_before_was(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(core, strip, _version(core, _node("a", "waves", params=WAVES)))
    for _ in range(10):
        before = _frame(strip, clock, 0.1)
    after = _version(core, _node("a", "waves", params={**WAVES, "depth": 0.95}))
    effect.show(after)
    assert np.abs(_frame(strip, clock, 0) - before).max() < 0.06 * 255
    assert effect.running is after


# ---- what goes wrong -------------------------------------------------------


@pytest.fixture
def break_shapes(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    """Make each node of the type shape fail, or work again."""
    works = DRAWERS["shape"].draw

    def fail(*_arguments: object) -> None:
        raise ZeroDivisionError("no shape")

    def broken(is_broken: bool) -> None:
        monkeypatch.setattr(DRAWERS["shape"], "draw", fail if is_broken else works)

    return broken


def _square(core: MagicMock) -> Version:
    """All of the light, white."""
    params: Json = {"shape": "square", "size": 2, "softness": 0}
    return _version(core, _node("edge", "shape", params=params))


def test_a_version_that_fails_gives_way_in_the_same_frame(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    break_shapes: Callable[[bool], None],
) -> None:
    good = _light(core, 0.5)
    effect = _run(core, strip, good)
    _frame(strip, clock)
    break_shapes(True)
    effect.show(_square(core))
    for _ in range(3):
        assert np.all(_frame(strip, clock) == 127.5)
    assert effect.running is good
    assert not effect.is_dark
    assert effect.failure is not None
    assert effect.failure.node_id == "edge"
    assert key_of(effect.failure.error) == "effect_part_not_drawn"

    effect.show(_light(core, 1))
    assert effect.failure is None
    assert np.all(_frame(strip, clock) == 255)


@pytest.fixture
def fail_next(monkeypatch: pytest.MonkeyPatch) -> list[Exception]:
    """What the next nodes of the type shape fail with, one each."""
    failures: list[Exception] = []
    works = DRAWERS["shape"].draw

    def draw(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        if failures:
            raise failures.pop()
        return works(drawer, params, moment, images)

    monkeypatch.setattr(DRAWERS["shape"], "draw", draw)
    return failures


@pytest.mark.parametrize(("seconds", "goes_back"), [(9, True), (11, False)])
def test_a_version_that_has_worked_for_a_while_is_not_given_up(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    fail_next: list[Exception],
    seconds: int,
    goes_back: bool,
) -> None:
    """One frame that fails after that starts it afresh."""
    old, new = _light(core, 0.5), _square(core)
    effect = _run(core, strip, old)
    _frame(strip, clock)
    effect.show(new)
    for _ in range(seconds * 10):
        _frame(strip, clock, 0.1)
    fail_next.append(ZeroDivisionError())
    assert _frame(strip, clock)[0, 0] == (127.5 if goes_back else 255)
    assert effect.running is (old if goes_back else new)
    assert not effect.is_dark


def test_a_version_that_breaks_late_gives_way_to_the_one_before(
    core: MagicMock, strip: Virtual, clock: _Clock, fail_next: list[Exception]
) -> None:
    """When it can't start afresh either."""
    old, new = _light(core, 0.5), _square(core)
    effect = _run(core, strip, old)
    _frame(strip, clock)
    effect.show(new)
    for _ in range(110):
        _frame(strip, clock, 0.1)
    fail_next.extend(ZeroDivisionError() for _ in range(9))
    assert _frame(strip, clock)[0, 0] == 127.5
    assert effect.running is old
    assert not effect.is_dark
    assert _frame(strip, clock)[0, 0] == 127.5


def test_a_version_that_fails_again_soon_after_its_fresh_start_is_given_up(
    core: MagicMock, strip: Virtual, clock: _Clock, fail_next: list[Exception]
) -> None:
    old, new = _light(core, 0.5), _square(core)
    effect = _run(core, strip, old)
    _frame(strip, clock)
    effect.show(new)
    for _ in range(110):
        _frame(strip, clock, 0.1)
    fail_next.append(ZeroDivisionError())
    assert _frame(strip, clock)[0, 0] == 255
    fail_next.append(ZeroDivisionError())
    assert _frame(strip, clock)[0, 0] == 127.5
    assert effect.running is old


def test_a_dark_light_does_not_go_back_to_the_version_that_failed(
    core: MagicMock, strip: Virtual, clock: _Clock, fail_next: list[Exception]
) -> None:
    effect = _run(core, strip, _square(core))
    _frame(strip, clock)
    fail_next.extend([ZeroDivisionError(), ZeroDivisionError()])
    _frame(strip, clock)
    assert effect.is_dark
    new = _square(core)
    effect.show(new)
    fail_next.append(ZeroDivisionError())
    assert _frame(strip, clock)[0, 0] == 255
    assert effect.running is new


def test_the_version_before_comes_back_at_its_own_pace(
    core: MagicMock, strip: Virtual, clock: _Clock, fail_next: list[Exception]
) -> None:
    effect = _run(core, strip, _light(core, {"formula": "x"}))
    in_full = _frame(strip, clock)
    fail_next.append(ZeroDivisionError())
    effect.show(_square(core), Pace.HALF_SIZE)
    np.testing.assert_array_equal(_frame(strip, clock), in_full)
    assert effect.pace is Pace.FULL


def test_two_changes_before_a_frame_keep_the_version_that_worked(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    break_shapes: Callable[[bool], None],
) -> None:
    good = _light(core, 0.5)
    effect = _run(core, strip, good)
    _frame(strip, clock)
    break_shapes(True)
    effect.show(_square(core))
    effect.show(_square(core))
    assert np.all(_frame(strip, clock) == 127.5)
    assert effect.running is good


def test_when_the_version_before_fails_too_it_is_the_one_that_is_tried_again(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    break_shapes: Callable[[bool], None],
) -> None:
    before = _square(core)
    effect = _run(core, strip, before)
    _frame(strip, clock)
    break_shapes(True)
    params: Json = {"shape": "square"}
    effect.show(_version(core, _node("newer", "shape", params=params)))
    assert not _frame(strip, clock).any()
    assert effect.is_dark
    assert effect.running is before
    # What went wrong with the version that was asked for.
    assert effect.failure is not None
    assert effect.failure.node_id == "newer"


def test_a_new_version_ends_the_dark_and_the_time_goes_on(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    break_shapes: Callable[[bool], None],
) -> None:
    effect = _run(core, strip, _square(core))
    for _ in range(5):
        _frame(strip, clock, 0.1)
    seconds = effect._memory.seconds
    break_shapes(True)
    _frame(strip, clock)
    assert effect.is_dark
    effect.show(_light(core, 1))
    assert np.all(_frame(strip, clock) == 255)
    assert effect._memory.seconds > seconds


def test_a_new_version_may_start_afresh_at_once(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Also when the one before did so a moment ago."""
    effect = _run(core, strip, _square(core))
    works = DRAWERS["shape"].draw
    # The first version twice, which is dark then, and the next one once.
    failures = iter([ZeroDivisionError() for _ in range(3)])

    def fail_three_times(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        for failure in failures:
            raise failure
        return works(drawer, params, moment, images)

    monkeypatch.setattr(DRAWERS["shape"], "draw", fail_three_times)
    assert not _frame(strip, clock).any()
    effect.show(_square(core))
    assert np.all(_frame(strip, clock) == 255)


def test_an_effect_that_fails_once_starts_afresh_in_the_same_frame(
    core: MagicMock, strip: Virtual, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = _run(core, strip, _square(core))
    _frame(strip, clock)
    remembered = effect._memory

    works = DRAWERS["shape"].draw
    failures = iter([ZeroDivisionError()])

    def fail_once(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        for failure in failures:
            raise failure
        return works(drawer, params, moment, images)

    monkeypatch.setattr(DRAWERS["shape"], "draw", fail_once)
    assert np.all(_frame(strip, clock) == 255)
    assert effect._memory is not remembered
    assert not effect.is_dark


def test_an_effect_that_keeps_failing_is_dark_and_tried_now_and_then(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    break_shapes: Callable[[bool], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    effect = _run(core, strip, _square(core))
    assert np.all(_frame(strip, clock) == 255)
    break_shapes(True)
    caplog.clear()
    for _ in range(100):
        assert not _frame(strip, clock, 0.05).any()
    assert effect.is_dark
    # As it was and afresh, and then not again for a while.
    assert [record.levelname for record in caplog.records] == ["ERROR", "WARNING"]

    break_shapes(False)
    assert not _frame(strip, clock, 0.1).any()
    assert np.all(_frame(strip, clock, 10) == 255)
    assert not effect.is_dark


# ---- too slow --------------------------------------------------------------


@pytest.fixture
def slow_shapes(clock: _Clock, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Each node of the type shape takes this many seconds for a full strip, and
    as much less as it has fewer pixels."""
    seconds = [0.0]
    works = DRAWERS["shape"].draw

    def slow(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        clock.now += seconds[0] * moment.grid.columns / 50
        return works(drawer, params, moment, images)

    monkeypatch.setattr(DRAWERS["shape"], "draw", slow)
    return seconds


def test_an_effect_that_is_too_slow_gets_coarser_then_rarer(
    core: MagicMock, strip: Virtual, clock: _Clock, slow_shapes: list[float]
) -> None:
    budget = budget_of(strip)
    assert budget == pytest.approx(1 / 240)
    effect = _run(core, strip, _version(core, _node("a", "shape")))
    paces: list[Pace] = []
    for share in (0.9, 1.5, 3.9, 4.5):
        slow_shapes[0] = share * budget
        for _ in range(60):
            assert _frame(strip, clock).any()
        paces.append(effect.pace)
    assert paces == [Pace.FULL, Pace.HALF_SIZE, Pace.HALF_RATE, Pace.HALF_RATE]
    assert effect.too_slow


def test_slow_frames_on_one_light_do_not_count_on_the_next(
    core: MagicMock,
    strip: Virtual,
    matrix: Virtual,
    clock: _Clock,
    slow_shapes: list[float],
) -> None:
    """It moves when the slow light has nearly had it drawn more coarsely."""
    effect = _run(core, strip, _version(core, _node("a", "shape")))
    slow_shapes[0] = 1.5 * budget_of(strip)
    for _ in range(15):
        _frame(strip, clock)
    assert effect.pace is Pace.FULL, "judged already"
    effect.deactivate()
    effect.activate(matrix)
    slow_shapes[0] = 0.0
    with matrix.lock:
        for _ in range(60):
            clock.now += 1 / 60
            effect.render()
            assert effect.pace is Pace.FULL


def test_at_half_the_size_each_pixel_is_drawn_twice(
    core: MagicMock, matrix: Virtual, clock: _Clock
) -> None:
    effect = _run(core, matrix, _light(core, {"formula": "x"}))
    effect.show(_light(core, {"formula": "x"}), Pace.HALF_SIZE)
    row = _frame(matrix, clock)[:, 0].reshape(4, 16)[3]
    np.testing.assert_allclose(row, np.repeat(255 * (np.arange(8) + 0.5) / 8, 2))


def test_half_the_size_of_an_odd_light_fits(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(core, strip, _light(core, 1))
    _configure(strip, grouping=7)
    effect.show(_light(core, 1), Pace.HALF_SIZE)
    frame = _frame(strip, clock)
    assert len(frame) == 8
    assert np.all(frame == 255)


def test_half_the_size_of_an_odd_matrix_keeps_its_rows(
    core: MagicMock, matrix: Virtual, clock: _Clock
) -> None:
    _configure(matrix, rows=9)
    effect = _run(core, matrix, _light(core, {"formula": "x"}))
    effect.show(_light(core, {"formula": "x"}), Pace.HALF_SIZE)
    rows = _frame(matrix, clock)[:63, 0].reshape(9, 7)
    expected = 255 * np.array([1, 1, 3, 3, 5, 5, 7]) / 8
    np.testing.assert_allclose(rows, np.tile(expected, (9, 1)))


def test_at_half_the_rate_the_time_goes_on_as_fast(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(core, strip, _light(core, {"formula": "t"}))
    _frame(strip, clock, 0.05)
    began = effect._memory.seconds
    effect.show(_light(core, {"formula": "t"}), Pace.HALF_RATE)
    levels = [float(_frame(strip, clock, 0.05)[0, 0]) for _ in range(8)]
    assert levels[1] == levels[2] < levels[3] == levels[4]
    assert effect._memory.seconds - began == pytest.approx(0.4)


def test_what_other_threads_do_does_not_make_an_effect_too_slow(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    slow_shapes: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _run(core, strip, _version(core, _node("a", "shape")))
    slow_shapes[0] = 9 * budget_of(strip)
    monkeypatch.setattr(time, "thread_time", _Clock())
    for _ in range(180):
        _frame(strip, clock)
    assert effect.pace is Pace.HALF_RATE
    assert not effect.too_slow
    monkeypatch.setattr(time, "thread_time", clock)
    for _ in range(60):
        _frame(strip, clock)
    assert effect.too_slow


# ---- trying one out --------------------------------------------------------


def test_a_trial_changes_nothing_on_the_light(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    effect = _run(core, strip, _version(core, _node("a", "waves", params=WAVES)))
    _frame(strip, clock)
    before = effect._memory.copy()
    running = effect.running
    changed = _version(core, _node("a", "waves", params={**WAVES, "speed": 5}))
    assert effect.try_out(changed) is Pace.FULL
    assert effect._memory == before
    assert effect.running is running


def test_a_trial_finds_what_fails(
    core: MagicMock,
    strip: Virtual,
    break_shapes: Callable[[bool], None],
) -> None:
    effect = _run(core, strip, _light(core, 1))
    break_shapes(True)
    with pytest.raises(NodeFailed) as failed:
        effect.try_out(_square(core))
    assert failed.value.node_id == "edge"


@pytest.mark.parametrize(
    ("share", "pace"), [(0.9, Pace.FULL), (1.1, Pace.HALF_SIZE), (1.9, Pace.HALF_SIZE)]
)
def test_a_trial_finds_the_pace(
    core: MagicMock,
    strip: Virtual,
    slow_shapes: list[float],
    share: float,
    pace: Pace,
) -> None:
    effect = _run(core, strip, _light(core, 1))
    slow_shapes[0] = share * budget_of(strip)
    assert effect.try_out(_square(core)) is pace


def test_a_slow_first_frame_does_not_count_in_a_trial(
    core: MagicMock,
    strip: Virtual,
    slow_shapes: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It makes the tables of colors."""
    effect = _run(core, strip, _light(core, 1))
    slow = DRAWERS["shape"].draw

    def slow_once(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        image = slow(drawer, params, moment, images)
        slow_shapes[0] = 0.0
        return image

    monkeypatch.setattr(DRAWERS["shape"], "draw", slow_once)
    slow_shapes[0] = 10 * budget_of(strip)
    assert effect.try_out(_square(core)) is Pace.FULL


def test_one_that_goes_on_from_another_leaves_that_as_it_is(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    waves = _version(core, _node("a", "waves", params=WAVES))
    covered = _run(core, strip, waves)
    _frame(strip, clock)
    before = covered._memory.copy()
    draft = BuiltEffect(core, {}, _version(core, _node("a", "waves", params=WAVES)))
    draft.go_on_from(covered)
    assert draft._memory == before
    core.virtuals.show_draft(strip.id, draft, MagicMock())
    _frame(strip, clock)
    assert draft._memory != before
    assert covered._memory == before


def test_one_that_goes_on_from_another_does_not_flash_for_an_old_hit(
    core: MagicMock, strip: Virtual, clock: _Clock
) -> None:
    follow = {"follow": "kick", "from": 0, "to": 1}
    before = _run(core, strip, _light(core, follow))
    audio = _audio(0)
    audio.kick_now.return_value = False
    _frame(strip, clock)
    _hear(before, audio)
    _frame(strip, clock)
    audio.kick_now.return_value = True
    _hear(before, audio)
    clock.now += 60
    after = BuiltEffect(core, {}, _light(core, follow))
    after.go_on_from(before)
    strip.set_effect(after, transition=False)
    assert _frame(strip, clock)[0, 0] == 0


def test_a_trial_does_not_count_what_other_threads_do(
    core: MagicMock,
    strip: Virtual,
    slow_shapes: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _run(core, strip, _light(core, 1))
    slow_shapes[0] = 10 * budget_of(strip)
    monkeypatch.setattr(time, "thread_time", _Clock())
    assert effect.try_out(_square(core)) is Pace.FULL


def test_the_work_of_the_first_frame_does_not_count_either(
    core: MagicMock,
    strip: Virtual,
    slow_shapes: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _run(core, strip, _light(core, 1))
    budget = budget_of(strip)
    slow_shapes[0] = 10 * budget  # with what other threads do
    worked = _Clock()
    monkeypatch.setattr(time, "thread_time", worked)
    monkeypatch.setattr("ledfx.effect_builder.version._THREAD_CLOCK_STEP_S", 0.0)
    work = itertools.chain([10 * budget], itertools.repeat(0.5 * budget))
    slow = DRAWERS["shape"].draw

    def working(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        worked.now += next(work)
        return slow(drawer, params, moment, images)

    monkeypatch.setattr(DRAWERS["shape"], "draw", working)
    assert effect.try_out(_square(core)) is Pace.FULL


@pytest.fixture
def windows_clock(monkeypatch: pytest.MonkeyPatch, clock: _Clock) -> _Clock:
    """The thread's clock goes on in steps. Its own work is what clock says,
    unless a test takes from that what other threads did (now, of the result)."""
    others = _Clock()
    others.now = 0.0
    step = 1 / 64
    monkeypatch.setattr("ledfx.effect_builder.version._THREAD_CLOCK_STEP_S", step)
    monkeypatch.setattr(
        time, "thread_time", lambda: math.floor((clock.now - others.now) / step) * step
    )
    return others


@pytest.mark.parametrize("share", [1.1, 1.5, 2.5, 3.5])
@pytest.mark.parametrize("since_last_step", [0.0, 0.004, 0.008, 0.012, 0.0155])
def test_what_is_too_slow_does_not_pass_a_coarse_clock(
    core: MagicMock,
    strip: Virtual,
    clock: _Clock,
    slow_shapes: list[float],
    windows_clock: _Clock,
    share: float,
    since_last_step: float,
) -> None:
    effect = _run(core, strip, _light(core, 1))
    slow_shapes[0] = share * budget_of(strip)
    clock.now = 1000.0 + since_last_step
    if share < 2:
        assert effect.try_out(_square(core)) is Pace.HALF_SIZE
    else:
        with pytest.raises(TooHeavy):
            effect.try_out(_square(core))


def test_a_coarse_clock_does_not_count_what_other_threads_do_either(
    core: MagicMock,
    strip: Virtual,
    slow_shapes: list[float],
    windows_clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _run(core, strip, _light(core, 1))
    held_up = 10 * budget_of(strip)
    slow_shapes[0] = held_up
    slow = DRAWERS["shape"].draw

    def held_up_by_others(
        drawer: Drawer, params: Params, moment: Moment, images: Mapping[str, Image]
    ) -> Image:
        windows_clock.now += held_up
        return slow(drawer, params, moment, images)

    monkeypatch.setattr(DRAWERS["shape"], "draw", held_up_by_others)
    assert effect.try_out(_square(core)) is Pace.FULL


def test_a_trial_refuses_what_is_too_slow_and_names_the_dearest_node(
    core: MagicMock, strip: Virtual, slow_shapes: list[float]
) -> None:
    effect = _run(core, strip, _light(core, 1))
    slow_shapes[0] = 2.1 * budget_of(strip)
    dear: Json = {"brightness": {"formula": "+".join(["sin(x * y)"] * 20)}}
    layered = _version(
        core,
        _node("top", "layer", inputs={"image": "edge", "below": "low"}),
        _node("edge", "shape", params=dear),
        _node("low", "layer", inputs={"image": "blue"}),
        _node("blue"),
    )
    with pytest.raises(TooHeavy) as refused:
        effect.try_out(layered)
    assert refused.value.dearest_node == "edge"


def test_an_effect_that_is_on_no_light_can_not_try_one_out(core: MagicMock) -> None:
    effect = BuiltEffect(core, {}, _light(core, 1))
    with pytest.raises(RuntimeError):
        effect.try_out(_light(core, 1))


@pytest.mark.parametrize("way", ["takes over", "new size"])
def test_at_half_the_rate_the_first_frame_is_drawn_too(
    core: MagicMock, strip: Virtual, way: str
) -> None:
    """Its pixels are new then, and black."""
    before = _run(core, strip, _light(core, 1))
    before.show(before.running, Pace.HALF_RATE)
    effect = before
    if way == "takes over":
        effect = BuiltEffect(core, {}, _light(core, 1))
        effect.go_on_from(before)
        strip.set_effect(effect, transition=False)
    else:
        effect.render()
        effect.render()
        _configure(strip, grouping=2)
    drawn: list[bool] = []
    for _ in range(3):
        assert effect.pixels is not None
        effect.pixels[:] = 0
        effect.render()
        drawn.append(bool(effect.pixels.any()))
    assert drawn == [True, False, True]
