"""An effect goes on from where it is while somebody drags one of its sliders, on the page
or with a fader: each step is a change of its settings, and is for that setting only."""

import asyncio
from collections.abc import Coroutine, Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.audio_service import AudioService
from ledfx.effects import Effect, EffectRegistry
from ledfx.effects.bleep import Bleep
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.fade import FadeEffect
from ledfx.effects.fire import Fire
from ledfx.effects.game_of_life import GameOfLifeVisualiser
from ledfx.effects.gifplayer import GifPlayer
from ledfx.effects.gradient import GradientEffect, TemporalGradientEffect
from ledfx.effects.keybeat2d import Keybeat2d
from ledfx.effects.real_strobe import Strobe
from ledfx.effects.single_color import SingleColorEffect
from ledfx.effects.temporal import TemporalEffect
from ledfx.effects.texter2d import Texter2d
from ledfx.effects.utils import image_asset
from tests.test_every_effect_at_two_frame_rates import (
    SLOW,
    Clock,
    effect_types,
    ledfx,  # noqa: F401 (a fixture)
    pictures,
    started,
)
from tests.test_utilities.fake_ledfx import fake_ledfx

new_generator = np.random.default_rng


class Loading:
    def __init__(self) -> None:
        self._waiting: list[Coroutine[object, object, object]] = []

    def add(self, _loop: object, coroutine: Coroutine[object, object, object]) -> None:
        self._waiting.append(coroutine)

    def load_all(self) -> None:
        while self._waiting:
            asyncio.run(_finish(self._waiting.pop(0)))


async def _finish(coroutine: Coroutine[object, object, object]) -> None:
    await coroutine


# They would show a test picture or write files.
LEFT_AS_THEY_ARE = {"test", "diag", "deep_diag", "advanced", "capture", "dump"}


@pytest.fixture(autouse=True)
def nothing_moves_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """Else the effects that draw at their own pace would move on during a test."""
    monkeypatch.setattr(TemporalEffect, "_planned_step", MagicMock(return_value=60.0))


@pytest.fixture(autouse=True)
def loading(monkeypatch: pytest.MonkeyPatch) -> Loading:
    """What the effects load, for load_all: no event loop runs here."""
    loading = Loading()
    monkeypatch.setattr(image_asset, "start_on_loop", loading.add)
    return loading


def other_switches(effect_type: str) -> dict[str, object]:
    """The switches of the effect, each the other way round than by default."""
    fields = EffectRegistry(fake_ledfx()).get_class(effect_type).config_model()
    return {
        name: not info.default
        for name, info in fields.model_fields.items()
        if isinstance(info.default, bool) and name not in LEFT_AS_THEY_ARE
    }


def change_nothing(effect: Effect) -> None:
    """What a slider does that is moved by next to nothing."""
    effect.update_config({"brightness": effect.config.brightness})


def effects_to_try() -> Iterator[tuple[str, dict[str, object]]]:
    """Each type, and settings that it is tried with."""
    classes = EffectRegistry(fake_ledfx()).classes()
    for effect_type in effect_types():
        yield effect_type, {}
        yield effect_type, other_switches(effect_type)
        effect_class = classes[effect_type]
        hidden = effect_class.HIDDEN_KEYS or ()
        if issubclass(effect_class, GradientEffect) and "gradient_roll" not in hidden:
            yield effect_type, {"gradient_roll": 5}


@pytest.mark.parametrize(("effect_type", "settings"), effects_to_try())
def test_an_effect_goes_on_while_a_slider_moves(
    ledfx: MagicMock,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    loading: Loading,
    effect_type: str,
    settings: dict[str, object],
) -> None:
    monkeypatch.setattr(AudioService, "min_volume", 0.0)
    # The same chance for both.
    monkeypatch.setattr(np.random, "default_rng", lambda seed=0: new_generator(seed))

    def load(_effect: Effect) -> None:
        loading.load_all()

    def load_and_change(effect: Effect) -> None:
        loading.load_all()
        change_nothing(effect)

    left_alone = pictures(ledfx, monkeypatch, effect_type, SLOW, load, **settings)
    dragged = pictures(
        ledfx, monkeypatch, effect_type, SLOW, load_and_change, **settings
    )
    np.testing.assert_array_equal(dragged, left_alone)


def test_fade_stays_at_its_color(ledfx: MagicMock) -> None:  # noqa: F811
    """It isn't among those above, as it draws at its own pace. So does the next one."""
    fade = started(ledfx, "fade")
    assert isinstance(fade, FadeEffect)
    fade.idx, fade.forward = 0.4, False
    change_nothing(fade)
    assert (fade.idx, fade.forward) == (0.4, False)


def test_a_gradient_that_rolls_goes_on(ledfx: MagicMock) -> None:  # noqa: F811
    effect = started(ledfx, "gradient", gradient_roll=5)
    assert isinstance(effect, TemporalGradientEffect)
    as_set = effect.get_gradient().copy()
    for _ in range(3):
        effect.effect_loop()
    rolled = effect.get_gradient().copy()
    assert not np.array_equal(rolled, as_set)

    change_nothing(effect)
    np.testing.assert_array_equal(effect.get_gradient(), rolled)
    effect.update_config({"gradient_roll": 0})  # its colors are where they are set
    np.testing.assert_array_equal(effect.get_gradient(), as_set)
    effect.update_config({"gradient_roll": 5, "gradient": "#0000ff"})
    assert (effect.get_gradient().T == (0, 0, 255)).all()


def test_moving_brightness_stays_where_it_is(ledfx: MagicMock) -> None:  # noqa: F811
    color = started(ledfx, "single_color", modulate=True)
    assert isinstance(color, SingleColorEffect)
    color._counter = 3.0
    change_nothing(color)
    assert color._counter == 3.0


# ---- what has to begin anew still does ----


@pytest.mark.parametrize(
    "changes",
    [{"text": "another text"}, {"height_percent": 50}, {"text_effect": "Fade"}],
)
def test_another_text_or_size_begins_anew(
    ledfx: MagicMock,  # noqa: F811
    changes: dict[str, object],
) -> None:
    texter = started(ledfx, "texter2d", text="two words")
    assert isinstance(texter, Texter2d)
    texter.render()
    before = texter.sentence
    texter.update_config({"brightness": 0.5})
    texter.render()
    assert texter.sentence is before
    texter.update_config(changes)
    texter.render()
    assert texter.sentence is not before


def test_a_text_goes_on_at_another_speed(ledfx: MagicMock) -> None:  # noqa: F811
    texter = started(ledfx, "texter2d", text="words", speed_option_1=1)
    assert isinstance(texter, Texter2d)
    texter.render()
    (word,) = texter.sentence.wordblocks
    texter.sentence.update(0.1)
    place = word.pose.x
    texter.update_config({"speed_option_1": 2})
    texter.render()
    assert word.pose.x == pytest.approx(place, abs=0.05)
    assert word.pose.d_pos[0] == 2

    texter.update_config({"speed_option_1": 0})  # it stands in the middle
    texter.render()
    assert word.pose.x == pytest.approx(0)


@pytest.mark.parametrize(
    ("effect_type", "place", "changes"),
    [
        ("keybeat2d", "frame_c", {"image_brightness": 0.5}),
        ("gifplayer", "steps_played", {"resize_method": "Slowest"}),
    ],
)
def test_only_another_picture_begins_anew(
    ledfx: MagicMock,  # noqa: F811
    loading: Loading,
    effect_type: str,
    place: str,
    changes: dict[str, object],
) -> None:
    """These make all its frames again."""
    effect = started(ledfx, effect_type)
    assert isinstance(effect, Keybeat2d | GifPlayer)
    effect.render()
    loading.load_all()
    first_frames = effect.frames
    setattr(effect, place, 3)

    effect.update_config(changes)
    effect.do_once()
    loading.load_all()
    assert effect.frames is not first_frames
    assert getattr(effect, place) == 3

    effect.update_config({"image_location": "builtin://test-pattern.png"})
    effect.do_once()
    loading.load_all()
    assert getattr(effect, place) == 0


def test_the_beat_stays_within_fewer_frames(
    ledfx: MagicMock,  # noqa: F811
    loading: Loading,
) -> None:
    many = {"ping_pong": True, "beat_frames": "0 2 4 6", "skip_frames": ""}
    effect = started(ledfx, "keybeat2d", **many)
    assert isinstance(effect, Keybeat2d)
    effect.render()
    loading.load_all()
    for fewer in (
        {"ping_pong": False},
        {"beat_frames": "0 2"},
        {"beat_frames": ""},
        {"ping_pong": False, "skip_frames": "1 2 3 4 5"},
    ):
        effect.update_config(many)
        effect.frame_c = effect.framecount - 1
        effect.beat_idx = effect.num_beat_frames - 1
        effect.update_config(fewer)
        effect.render()
        assert effect.frame_c < effect.framecount
        assert effect.beat_idx < max(1, effect.num_beat_frames)


def test_cells_live_on_until_the_matrix_changes(ledfx: MagicMock) -> None:  # noqa: F811
    life = started(ledfx, "game_of_life")
    assert isinstance(life, GameOfLifeVisualiser)
    life.render()
    game = life.game
    life.update_config({"base_game_speed": 10})
    life.render()
    assert life.game is game

    virtual = life._virtual
    assert virtual is not None
    virtual.replace_config(virtual.config.model_copy(update={"rows": 4}))
    life.set_init()
    life.render()
    assert life.game is not game
    assert life.game is not None
    assert life.game.board.shape == (life.r_height, life.r_width)


def test_the_peaks_of_another_number_of_bars(ledfx: MagicMock) -> None:  # noqa: F811
    equalizer = started(ledfx, "equalizer2d", bands=4, peak_marks=True)
    assert isinstance(equalizer, Equalizer2d)
    for bands in (4, 7, 2):
        equalizer.update_config({"bands": bands})
        equalizer.render()
        assert len(equalizer.peaks) == bands + 1


def test_strobe_without_steps_has_the_first_color(
    ledfx: MagicMock,  # noqa: F811
) -> None:
    strobe = started(ledfx, "real_strobe", color_step=0.25, color_shift_delay=1)
    assert isinstance(strobe, Strobe)
    audio = MagicMock()
    for second in (10, 12, 14):
        audio.block_time.return_value = second
        strobe.audio_data_updated(audio)
    assert strobe.color_idx == 0.75

    strobe.update_config({"color_step": 0})
    strobe.audio_data_updated(audio)
    np.testing.assert_array_equal(
        strobe.bass_strobe_color, strobe.get_gradient_color(0)
    )


def test_more_or_fewer_sparks(ledfx: MagicMock) -> None:  # noqa: F811
    fire = started(ledfx, "fire", intensity=10)
    assert isinstance(fire, Fire)
    fire.sparks[:] = 0.7
    fire.update_config({"intensity": 15})
    assert (fire.sparks > 0).sum() == 10  # those that burned go on
    fire.update_config({"intensity": 5})
    assert len(fire.sparks) == len(fire.sparkX) == 5
    fire.render()


def test_a_light_that_was_off_does_not_catch_up(
    ledfx: MagicMock,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bleep would else draw all that it would have shown meanwhile."""
    clock = Clock(monkeypatch)
    bleep = started(ledfx, "bleep")
    assert isinstance(bleep, Bleep)
    bleep.render()
    virtual = bleep._virtual
    assert virtual is not None
    bleep.deactivate()
    clock.now += 3600
    bleep.activate(virtual)
    bleep.render()
    assert bleep.bleeper.last_time == clock.now
