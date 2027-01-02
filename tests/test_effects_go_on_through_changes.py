"""An effect goes on from where it is while somebody drags one of its sliders, on the page
or with a fader: each step is a change of its settings, and is for that setting only."""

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
from ledfx.effects.single_color import SingleColorEffect
from ledfx.effects.temporal import TemporalEffect
from ledfx.effects.texter2d import Texter2d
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
# They would show a test picture or write files.
LEFT_AS_THEY_ARE = {"test", "diag", "deep_diag", "advanced", "capture", "dump"}


@pytest.fixture(autouse=True)
def nothing_moves_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """Else the effects that draw at their own pace would move on during a test."""
    monkeypatch.setattr(TemporalEffect, "_planned_step", MagicMock(return_value=60.0))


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


@pytest.mark.parametrize("switches", ["by default", "the other way round"])
@pytest.mark.parametrize("effect_type", effect_types())
def test_an_effect_goes_on_while_a_slider_moves(
    ledfx: MagicMock,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    effect_type: str,
    switches: str,
) -> None:
    monkeypatch.setattr(AudioService, "min_volume", 0.0)
    # The same chance for both.
    monkeypatch.setattr(np.random, "default_rng", lambda seed=0: new_generator(seed))
    settings = {} if switches == "by default" else other_switches(effect_type)

    left_alone = pictures(ledfx, monkeypatch, effect_type, SLOW, **settings)
    dragged = pictures(
        ledfx, monkeypatch, effect_type, SLOW, change_nothing, **settings
    )
    np.testing.assert_array_equal(dragged, left_alone)


def test_fade_stays_at_its_color(ledfx: MagicMock) -> None:  # noqa: F811
    """It isn't among those above, as it draws at its own pace. So does the next one."""
    fade = started(ledfx, "fade")
    assert isinstance(fade, FadeEffect)
    fade.idx, fade.forward = 0.4, False
    change_nothing(fade)
    assert (fade.idx, fade.forward) == (0.4, False)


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
