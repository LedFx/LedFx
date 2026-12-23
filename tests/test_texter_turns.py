"""Texter's words that take turns: in a Carousel, with a Pulse, or with a Fade."""

import math
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import replace_model
from ledfx.effects.number import Number
from ledfx.effects.texter2d import TEXT_EFFECT_MAPPING, Texter2d
from ledfx.effects.utils.pose import Pose
from ledfx.effects.utils.words import Textblock
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualId("matrix")
TURNS = ["Carousel", "Pulse", "Fade"]
A_TURN_S = 2.0
FPS = 50


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        light = core.virtuals.get_or_raise(MATRIX)
        light.replace_config(replace_model(light.config, rows=4))
        yield core


def _texter(
    ledfx: MagicMock, text_effect: str, text: str = "one two six", **config: object
) -> Texter2d:
    """It has drawn its first frame. Nothing is heard."""
    settings = {
        "text": text,
        "text_effect": text_effect,
        "value_option_1": A_TURN_S / 5,
        "font": "Blade-5x8",
        **config,
    }
    virtual = ledfx.virtuals.set_effect(MATRIX, "texter2d", cfg(settings))
    texter = virtual.active_effect
    assert isinstance(texter, Texter2d)
    texter.passed = 0.0
    texter.render()
    return texter


def _go_on(texter: Texter2d, seconds: float, fps: int = FPS) -> None:
    for _ in range(round(seconds * fps)):
        texter.passed = 1 / fps
        texter.render()


def _word(texter: Texter2d, text: str) -> Textblock:
    [word] = [word for word in texter.sentence.wordblocks if word.text == text]
    return word


def _seen(texter: Texter2d) -> dict[str, float]:
    """The words that can be seen, with how bright they are."""
    return {
        word.text: word.pose.alpha
        for word in texter.sentence.wordblocks
        if word.pose.life > 0 and word.pose.alpha > 0.01
    }


def _poses(texter: Texter2d) -> list[Pose]:
    return [word.pose for word in texter.sentence.wordblocks]


def _brightness(texter: Texter2d) -> float:
    return float(np.asarray(texter.matrix, dtype=float).sum())


def test_each_text_effect_moves_the_words_in_its_own_way(ledfx: MagicMock) -> None:
    drawn = set()
    for text_effect in TEXT_EFFECT_MAPPING:
        texter = _texter(ledfx, text_effect)
        texter.lows_impulse = texter.mids_impulse = texter.high_impulse = 0.4
        _go_on(texter, 0.7 * A_TURN_S)
        poses = [word.pose for word in texter.sentence.wordblocks]
        drawn.add(tuple((p.x, p.y, p.size, p.alpha, p.life > 0) for p in poses))
    assert len(drawn) == len(TEXT_EFFECT_MAPPING)


@pytest.mark.parametrize("text_effect", TURNS)
def test_every_word_has_its_turn_in_the_order_of_the_text(
    ledfx: MagicMock, text_effect: str
) -> None:
    texter = _texter(ledfx, text_effect)
    brightest = []
    for _ in range(4):
        _go_on(texter, A_TURN_S / 4)
        seen = _seen(texter)
        brightest.append(max(seen, key=seen.__getitem__))
        word = _word(texter, brightest[-1])
        assert (word.pose.x, word.pose.y) == pytest.approx((0, 0), abs=1e-9)
        assert word.pose.alpha == 1
        _go_on(texter, A_TURN_S * 3 / 4)
    assert brightest == ["one", "two", "six", "one"]


@pytest.mark.parametrize("text_effect", TURNS)
@pytest.mark.parametrize("sound", [0.0, 0.3])
def test_the_words_change_as_fast_at_any_frame_rate(
    ledfx: MagicMock, text_effect: str, sound: float
) -> None:
    def poses_after_a_while(fps: int) -> list[float]:
        texter = _texter(ledfx, text_effect, option_1=True)
        texter.lows_impulse = sound
        _go_on(texter, 3.7, fps)
        texter.passed = 0.0
        texter.render()
        poses = [word.pose for word in texter.sentence.wordblocks]
        return [value for p in poses for value in (p.x, p.y, p.size, p.alpha)]

    usual = poses_after_a_while(60)
    assert poses_after_a_while(30) == pytest.approx(usual, abs=1e-6)
    assert poses_after_a_while(120) == pytest.approx(usual, abs=1e-6)


@pytest.mark.parametrize(
    ("text_effect", "a_second"), [("Carousel", 1), ("Pulse", 2), ("Fade", 2)]
)
def test_the_words_change_twice_a_second_at_most(
    ledfx: MagicMock, text_effect: str, a_second: int
) -> None:
    """Not with the shortest time per word, nor with the loudest bass."""
    texter = _texter(ledfx, text_effect, value_option_1=0, option_1=True, multiplier=10)
    texter.lows_impulse = 1.0
    turns: list[int] = []
    for _ in range(3 * FPS):
        _go_on(texter, 1 / FPS)
        if not turns or turns[-1] != texter.sentence.word_focused_on:
            turns.append(texter.sentence.word_focused_on)
    assert len(turns) in (3 * a_second, 3 * a_second + 1)


@pytest.mark.parametrize("text_effect", TURNS)
@pytest.mark.parametrize(("option_1", "faster"), [(True, 1.5), (False, 1)])
def test_the_bass_hurries_the_words_with_extra_movement(
    ledfx: MagicMock, text_effect: str, option_1: bool, faster: float
) -> None:
    texter = _texter(ledfx, text_effect, option_1=option_1)
    texter.lows_impulse = 0.5
    _go_on(texter, A_TURN_S / 4)
    assert texter.sentence.word_focus == pytest.approx(faster / 4, rel=0.05)


@pytest.mark.parametrize("text_effect", TURNS)
def test_a_long_word_fits_the_display(ledfx: MagicMock, text_effect: str) -> None:
    texter = _texter(ledfx, text_effect, text="extraordinarily")
    texter.lows_impulse = 1.0
    _go_on(texter, 1 / FPS)
    [word] = texter.sentence.wordblocks
    assert word.w_width > 2
    assert word.w_width * word.pose.size == pytest.approx(2)


@pytest.mark.parametrize("text_effect", TURNS)
def test_a_text_without_any_width_is_drawn(ledfx: MagicMock, text_effect: str) -> None:
    """A letter that can't be seen, so small that a space has no width either."""
    texter = _texter(
        ledfx, text_effect, text="\u200b", font="Roboto Regular", height_percent=25
    )
    _go_on(texter, 1 / FPS)
    [word] = texter.sentence.wordblocks
    assert (word.w_width, texter.sentence.space_block.w_width) == (0, 0)
    assert (word.pose.x, word.pose.y) == (0, 0)


@pytest.mark.parametrize("text_effect", TURNS)
def test_the_brightness_follows_the_sound_only_when_asked(
    ledfx: MagicMock, text_effect: str
) -> None:
    def brightness(alpha: bool, sound: float) -> float:
        texter = _texter(ledfx, text_effect, alpha=alpha)
        texter.lows_impulse = texter.mids_impulse = texter.high_impulse = sound
        _go_on(texter, 1 / FPS)
        return sum(_seen(texter).values())

    assert brightness(False, 0.0) == brightness(False, 0.5)
    assert brightness(True, 0.0) < brightness(True, 0.5) < brightness(False, 0.5)


@pytest.mark.parametrize("text_effect", TURNS)
def test_a_new_text_starts_with_its_first_word(
    ledfx: MagicMock, text_effect: str
) -> None:
    texter = _texter(ledfx, text_effect)
    _go_on(texter, 2.5 * A_TURN_S)
    texter.update_config({"text": "four"})
    _go_on(texter, 1 / FPS)
    assert _seen(texter) == {"four": 1}
    assert _brightness(texter) > 0


@pytest.mark.parametrize("text_effect", TEXT_EFFECT_MAPPING)
def test_a_number_stands_still_whatever_text_effect_is_stored(
    ledfx: MagicMock, text_effect: str
) -> None:
    """Its form has no such setting, but it takes the settings of Texter."""
    settings = cfg({"text_effect": text_effect})
    number = ledfx.virtuals.set_effect(MATRIX, "number", settings).active_effect
    assert isinstance(number, Number)
    for value in (0.0, 1.0, 22.5):
        number.display_value = value
        for _ in range(2):
            number.passed = 0.5
            number.render()
            poses = [word.pose for word in number.sentence.wordblocks]
            assert [(p.x, p.y, p.ang, p.size) for p in poses] == [(0, 0, 0, 1)]


def test_the_word_that_has_its_turn_is_drawn_last(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over the others, which are drawn in the order of the text."""
    texter = _texter(ledfx, "Spokes")
    drawn: list[str] = []

    def note(word: Textblock, *_arguments: object) -> None:
        drawn.append(word.text)

    monkeypatch.setattr(Textblock, "render", note)
    orders = []
    for focused_on in range(3):
        texter.sentence.word_focused_on = focused_on
        drawn.clear()
        texter.passed = 0.0
        texter.render()
        orders.append(" ".join(drawn))
    assert orders == ["two six one", "one six two", "one two six"]


# ---- Carousel ----------------------------------------------------------------------


def test_the_words_behind_are_smaller_darker_and_higher(ledfx: MagicMock) -> None:
    texter = _texter(ledfx, "Carousel", text="one two six ten")
    front, beside, behind, other_side = (w.pose for w in texter.sentence.wordblocks)
    assert front.size == 1
    assert front.size > beside.size > behind.size > 0
    assert front.alpha > beside.alpha > behind.alpha > 0
    assert front.y > beside.y > behind.y  # up is less
    assert beside.x > 0 > other_side.x
    assert (beside.size, beside.y) == pytest.approx((other_side.size, other_side.y))


@pytest.mark.parametrize(("text", "side"), [("one two six", 1), ("אחת שתיים שלוש", -1)])
def test_the_next_word_comes_from_where_the_text_goes_on(
    ledfx: MagicMock, text: str, side: int
) -> None:
    """Also the first one, after the last."""
    texter = _texter(ledfx, "Carousel", text=text)
    _, second, third = texter.sentence.wordblocks
    for following in (second, third, texter.sentence.wordblocks[0]):
        before = following.pose.x
        assert math.copysign(1, before) == side
        _go_on(texter, 0.95 * A_TURN_S)
        assert 0 < side * following.pose.x < abs(before) / 2
        _go_on(texter, 0.05 * A_TURN_S)


def test_what_is_in_front_is_drawn_over_the_rest(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    texter = _texter(ledfx, "Carousel", text="one two six ten")
    drawn: list[Textblock] = []

    def note(word: Textblock, *_arguments: object) -> None:
        drawn.append(word)

    monkeypatch.setattr(Textblock, "render", note)
    for _ in range(4 * int(A_TURN_S * 10)):
        drawn.clear()
        _go_on(texter, 1 / 10, fps=10)
        sizes = [word.pose.size for word in drawn]
        assert len(sizes) == 4
        assert sizes == sorted(sizes)


def test_the_ring_turns_without_a_jump(ledfx: MagicMock) -> None:
    """Also from the last word to the first."""
    texter = _texter(ledfx, "Carousel")
    words = texter.sentence.wordblocks
    before = [word.pose.x for word in words]
    for _ in range(round(3.5 * A_TURN_S * 100)):
        _go_on(texter, 1 / 100, fps=100)
        now = [word.pose.x for word in words]
        assert now == pytest.approx(before, abs=0.1)
        before = now


def test_the_ring_starts_and_stops_softly(ledfx: MagicMock) -> None:
    texter = _texter(ledfx, "Carousel")
    pose = _word(texter, "two").pose

    def angle() -> float:
        return math.atan2(pose.x / texter.carousel_radius, 4 * pose.y + 1)

    _go_on(texter, 0.6 * A_TURN_S)  # so long the first word stays
    angles = [angle()]
    for _ in range(8):
        _go_on(texter, 0.05 * A_TURN_S)
        angles.append(angle())
    steps = np.abs(np.diff(angles))
    assert max(steps[0], steps[-1]) < max(steps) / 3


def test_the_ring_of_a_short_text_is_half_as_wide_as_the_display(
    ledfx: MagicMock,
) -> None:
    """So that its words don't stand on top of each other."""
    texter = _texter(ledfx, "Carousel", text="i i i i")
    [_, beside, _, other_side] = _poses(texter)
    assert (beside.x, other_side.x) == pytest.approx((0.5, -0.5))


# ---- Pulse -------------------------------------------------------------------------


def test_a_word_grows_with_the_bass_to_its_full_size(ledfx: MagicMock) -> None:
    texter = _texter(ledfx, "Pulse")
    sizes = []
    for bass in (0.0, 0.5, 1.0, 3.0):
        texter.lows_impulse = bass
        _go_on(texter, 1 / FPS)
        assert set(_seen(texter)) == {"one"}
        sizes.append(_word(texter, "one").pose.size)
    assert sizes == pytest.approx([0.5, 0.75, 1, 1])


def _sizes_after_a_kick(texter: Texter2d, fps: int, seconds: float) -> list[float]:
    """At each tenth of a second."""
    sizes = []
    texter.lows_impulse = 1.0
    texter.passed = 0.0
    texter.render()
    texter.lows_impulse = 0.0
    for _ in range(round(seconds * 10)):
        _go_on(texter, 0.1, fps)
        [seen] = _seen(texter)
        sizes.append(_word(texter, seen).pose.size)
    return sizes


@pytest.mark.parametrize("fps", [30, 60, 120])
def test_a_word_shrinks_slowly_after_a_kick(ledfx: MagicMock, fps: int) -> None:
    sizes = _sizes_after_a_kick(_texter(ledfx, "Pulse"), fps, 0.8)
    gone = [1 / 36, 4 / 36, 9 / 36, 16 / 36, 25 / 36, 1, 1, 1]
    assert sizes == pytest.approx([1 - part / 2 for part in gone])


@pytest.mark.parametrize("alpha", [False, True])
def test_a_word_swells_with_a_fast_bass_and_does_not_flicker(
    ledfx: MagicMock, alpha: bool
) -> None:
    """Eight kicks a second."""
    texter = _texter(ledfx, "Pulse", alpha=alpha)
    light = []
    for frame in range(4 * 64):
        texter.lows_impulse = 1.0 if frame % 8 == 0 else 0.0
        _go_on(texter, 1 / 64, fps=64)
        [pose] = [pose for pose in _poses(texter) if pose.life > 0]
        light.append(pose.alpha * pose.size**2)
    assert min(light) > 0.9 * max(light)


# ---- Fade --------------------------------------------------------------------------


def test_one_word_fades_out_while_the_next_fades_in(ledfx: MagicMock) -> None:
    texter = _texter(ledfx, "Fade")
    seen = []
    for _ in range(FPS):
        _go_on(texter, A_TURN_S / FPS)
        seen.append(_seen(texter))
    assert seen[FPS // 2] == {"one": 1}
    both = [each for each in seen if len(each) == 2]
    assert len(both) == pytest.approx(0.4 * FPS, abs=2)
    for each in both:
        assert set(each) == {"one", "two"}
        assert sum(each.values()) == pytest.approx(1)
    fading_out = [each["one"] for each in both]
    assert fading_out == sorted(fading_out, reverse=True)


def test_a_single_word_fades_out_and_in_again(ledfx: MagicMock) -> None:
    texter = _texter(ledfx, "Fade", text="one")
    alphas = []
    for _ in range(100):
        _go_on(texter, A_TURN_S / 100, fps=50)
        alphas.append(_word(texter, "one").pose.alpha)
    assert min(alphas) < 0.1
    assert alphas[0] == 1
    assert alphas[-1] > 0.9
