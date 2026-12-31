"""The effects that a Blender runs itself, its parts (ledfx/effects/parts.py)."""

import logging
import timeit
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import replace_model
from ledfx.devices import MatrixShape
from ledfx.drawing import Drawing
from ledfx.effects import Effect, EffectRegistry, parts
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.blender import Blender
from ledfx.effects.parts import EffectWithParts
from ledfx.effects.soap2d import Soap2D
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import Virtual
from tests.test_on_demand_analysis import HOP, Player
from tests.test_utilities.clock import HandClock
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import add_virtual, cfg, running_core

MATRIX = VirtualId("matrix")
ROWS, COLUMNS = 4, 16
RED, GREEN, WHITE, BLACK = (255, 0, 0), (0, 255, 0), (255, 255, 255), (0, 0, 0)

Pixels = NDArray[np.floating]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The light "matrix" has 4 rows of 16. The effects that step in their own time
    stand still: frame does their steps."""
    for core in running_core(monkeypatch):
        core.drawing.stop(1)
        change_light(core, rows=ROWS)
        yield core


def light(ledfx: MagicMock) -> Virtual:
    return ledfx.virtuals.get_or_raise(MATRIX)


def change_light(ledfx: MagicMock, **changes: object) -> None:
    virtual = light(ledfx)
    virtual.replace_config(replace_model(virtual.config, **changes))


def step(effect: Effect) -> None:
    if isinstance(effect, TemporalEffect) and effect.is_active:
        effect.step()


def part(ledfx: MagicMock, effect_type: str, **settings: object) -> Effect:
    return ledfx.effects.create(type=effect_type, ledfx=ledfx, config=cfg(settings))


def plain(ledfx: MagicMock, color: str) -> Effect:
    return part(ledfx, "single_color", color=color, modulate=False)


def blender_on(ledfx: MagicMock, **settings: object) -> Blender:
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg(settings))
    blender = light(ledfx).active_effect
    assert isinstance(blender, Blender)
    return blender


def with_plain_parts(ledfx: MagicMock) -> Blender:
    """All white on the mask, so its foreground is to be seen: red."""
    blender = blender_on(ledfx)
    blender.put_part("mask", plain(ledfx, "white"))
    blender.put_part("foreground", plain(ledfx, "red"))
    blender.put_part("background", plain(ledfx, "green"))
    return blender


def frame(blender: Blender) -> Pixels:
    for a_part in blender.parts.values():
        step(a_part)
    blender._render()
    pixels = blender.get_pixels()
    assert pixels is not None
    return pixels


def test_a_blender_mixes_its_parts_in_the_same_frame(ledfx: MagicMock) -> None:
    blender = with_plain_parts(ledfx)
    assert np.all(frame(blender) == RED)

    blender.put_part("mask", plain(ledfx, "black"))
    assert np.all(frame(blender) == GREEN)


@pytest.mark.parametrize("name", Blender.PARTS)
def test_a_blender_that_has_lost_a_picture_is_black(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    blender = with_plain_parts(ledfx)
    assert np.all(frame(blender) == RED)
    blender.put_part(name, None)
    with caplog.at_level(logging.WARNING):
        assert np.all(frame(blender) == BLACK)
    assert not caplog.records  # nothing is wrong
    blender.put_part(name, plain(ledfx, "white"))
    assert np.any(frame(blender) != BLACK)


def test_what_can_be_a_part(ledfx: MagicMock) -> None:
    blender = blender_on(ledfx)
    with pytest.raises(TypeError):
        blender.put_part("mask", part(ledfx, "blender"))
    with pytest.raises(ValueError):
        blender.put_part("sky", plain(ledfx, "red"))
    assert blender.parts == {}


def test_the_drawing_hears_of_another_part(ledfx: MagicMock) -> None:
    """Whether one drawing thread is better or two has to be found out again."""
    blender = with_plain_parts(ledfx)
    ledfx.drawing = MagicMock()
    ledfx.drawing.has_run_for.return_value = 0.0

    assert light(ledfx).try_to_put_part(blender, "mask", plain(ledfx, "black"))

    ledfx.drawing.has_changed.assert_called_once_with(light(ledfx)._frames)


def test_a_changed_part_leaves_the_others_running(ledfx: MagicMock) -> None:
    blender = with_plain_parts(ledfx)
    before = dict(blender.parts)
    pixels = blender.pixels

    blender.put_part("foreground", plain(ledfx, "white"))

    assert not before["foreground"].is_active
    assert blender.parts["mask"] is before["mask"]
    assert blender.parts["mask"].is_active
    assert blender.pixels is pixels
    assert np.all(frame(blender) == WHITE)


def test_the_part_before_stays_until_the_new_one_has_something_to_show(
    ledfx: MagicMock,
) -> None:
    """A light may draw its next frame before the first step of a new part. That frame
    was black."""
    blender = with_plain_parts(ledfx)
    assert np.all(frame(blender) == RED)

    # Somebody tries one after the other.
    for color in ("blue", "white"):
        blender.put_part("foreground", plain(ledfx, color))
        blender._render()
        assert np.all(blender.pixels == RED)
    assert np.all(frame(blender) == WHITE)

    # Of another size, it can't be mixed with the others.
    blender.put_part("foreground", plain(ledfx, "red"))
    change_light(ledfx, rows=ROWS * 2)
    blender._render()
    assert np.all(blender.pixels == BLACK)
    assert np.all(frame(blender) == RED)


def test_the_first_part_in_a_place_begins_black(ledfx: MagicMock) -> None:
    """So was the Blender without it."""
    blender = with_plain_parts(ledfx)
    blender.put_part("foreground", None)
    assert np.all(frame(blender) == BLACK)
    blender.put_part("foreground", plain(ledfx, "white"))
    blender._render()
    assert np.all(blender.pixels == BLACK)
    assert np.all(frame(blender) == WHITE)


def test_the_part_before_goes_when_the_step_of_the_new_one_raises(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    blender = with_plain_parts(ledfx)
    frame(blender)
    broken = plain(ledfx, "white")
    monkeypatch.setattr(broken, "effect_loop", MagicMock(side_effect=OSError("broken")))
    blender.put_part("foreground", broken)
    assert np.all(frame(blender) == BLACK)


def test_the_part_before_goes_when_the_new_one_is_stopped(ledfx: MagicMock) -> None:
    blender = with_plain_parts(ledfx)
    frame(blender)
    new = plain(ledfx, "white")
    blender.put_part("foreground", new)
    new._deactivate()
    blender._render()
    assert np.all(blender.pixels == BLACK)


def test_the_part_before_goes_when_the_step_of_the_new_one_hangs(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    blender = with_plain_parts(ledfx)
    frame(blender)
    monkeypatch.setattr(parts, "LONGEST_WAIT_FOR_A_STEP_S", 0.0)
    blender.put_part("foreground", plain(ledfx, "white"))
    blender._render()
    assert np.all(blender.pixels == BLACK)
    assert np.all(frame(blender) == WHITE)  # it ended after all


def test_a_part_waits_no_longer_than_asked_for_a_frame_that_hangs(
    ledfx: MagicMock,
) -> None:
    blender = with_plain_parts(ledfx)
    foreground = blender.parts["foreground"]
    new = plain(ledfx, "white")
    with blender.lock:
        assert not blender.put_part("foreground", new, timeout=0.01)
    assert blender.parts["foreground"] is foreground
    assert foreground.is_active
    assert not new.is_active


@pytest.mark.parametrize("name", ["mask", "background"])
def test_a_late_frame_of_soap_as_a_part_counts_as_one_on_time(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A part goes by the frame rate of the Blender's light."""
    now = 1000.0
    monkeypatch.setattr(timeit, "default_timer", lambda: now)
    monkeypatch.setattr(light(ledfx), "refresh_rate", 30)  # two smears a frame
    blender = with_plain_parts(ledfx)
    soap = part(ledfx, "soap2d")
    assert isinstance(soap, Soap2D)
    smear = MagicMock(side_effect=soap._smear_axis_signed_oob)
    monkeypatch.setattr(soap, "_smear_axis_signed_oob", smear)
    blender.put_part(name, soap)

    def smears_in_ten_frames(pause: float) -> int:
        nonlocal now
        smear.reset_mock()
        for _ in range(10):
            now += pause
            blender._render()
        return smear.call_count // 2  # along the rows, then the columns

    # The first frame does one: how long a smear takes is not known yet.
    smears_in_ten_frames(1 / 30)
    assert smears_in_ten_frames(1 / 30) == 20
    assert smears_in_ten_frames(0.2) == 22  # a tenth over is still on time


def test_parts_stop_with_their_blender(ledfx: MagicMock) -> None:
    ledfx.drawing = Drawing()
    blender = with_plain_parts(ledfx)
    parts = list(blender.parts.values())
    steps = blender.own_draws
    assert len(steps) == 3
    assert all(ledfx.drawing.is_drawn(drawn) for drawn in steps)

    light(ledfx).clear_active_effect()

    assert not any(p.is_active for p in parts)
    assert not any(ledfx.drawing.is_drawn(drawn) for drawn in steps)


def test_one_part_that_does_not_stop_keeps_no_other_running(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    blender = with_plain_parts(ledfx)
    monkeypatch.setattr(
        blender.parts["mask"], "deactivate", MagicMock(side_effect=OSError("stuck"))
    )
    blender._deactivate()
    [error] = logged(caplog, "ledfx.effects.parts", logging.ERROR)
    assert "mask" in error.getMessage()
    assert not blender.is_active
    assert not blender.parts["foreground"].is_active
    assert not blender.parts["background"].is_active
    blender.parts["mask"]._active = False


def test_a_part_that_fails_is_black_and_logged_once(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    blender = with_plain_parts(ledfx)
    fails = MagicMock(side_effect=ZeroDivisionError("division by zero"))
    foreground = blender.parts["foreground"]
    monkeypatch.setattr(foreground, "render", fails)

    def errors_of_two_frames() -> int:
        caplog.clear()
        assert np.all(frame(blender) == BLACK)
        assert np.all(frame(blender) == BLACK)
        return len([r for r in caplog.records if r.levelno == logging.ERROR])

    assert errors_of_two_frames() == 1
    assert "foreground" in caplog.messages[-1]
    assert errors_of_two_frames() == 0
    # With other settings it may work, or fail in another way.
    foreground.update_config({"brightness": 0.5})
    assert errors_of_two_frames() == 1

    # The others are still there.
    blender.put_part("mask", plain(ledfx, "black"))
    assert np.all(frame(blender) == GREEN)


def test_a_part_that_does_not_start(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    blender = with_plain_parts(ledfx)
    foreground = blender.parts["foreground"]
    broken = plain(ledfx, "white")
    fails = MagicMock(side_effect=OSError("no such picture"))

    def errors_of_the_foreground() -> int:
        errors = logged(caplog, "ledfx.effects.parts", logging.ERROR)
        return len([e for e in errors if "foreground" in e.getMessage()])

    monkeypatch.setattr(broken, "on_activate", fails, raising=False)
    monkeypatch.setattr(type(broken), "on_activate", fails, raising=False)

    # Whoever chooses it hears of it, and the one before stays.
    with pytest.raises(OSError, match="no such picture"):
        blender.put_part("foreground", broken)
    assert blender.parts["foreground"] is foreground
    assert np.all(frame(blender) == RED)

    # When the light starts anew, nobody asked for it: it is black.
    blender._deactivate()
    blender.activate(light(ledfx))
    assert errors_of_the_foreground() == 1
    assert blender.is_active
    assert np.all(frame(blender) == BLACK)

    # Each change of the Blender tries it again. The log has it already.
    caplog.clear()
    for cutoff in (0.9, 0.8, 0.7):
        blender.update_config({"mask_cutoff": cutoff})
    assert errors_of_the_foreground() == 0
    foreground.update_config({"brightness": 0.5})
    blender.update_config({"mask_cutoff": 0.6})
    assert errors_of_the_foreground() == 1

    monkeypatch.undo()
    blender.update_config({"mask_cutoff": 1.0})
    assert foreground.is_active
    assert frame(blender).any()


@pytest.mark.parametrize("effect_type", ["texter2d", "gradient"])
def test_parts_follow_the_shape_of_the_light(
    ledfx: MagicMock, effect_type: str
) -> None:
    """One drawn in rows and one drawn along the light: other rows, a quarter turn,
    and fewer pixels."""
    blender = with_plain_parts(ledfx)
    blender.put_part("foreground", part(ledfx, effect_type))
    foreground = blender.parts["foreground"]
    frame(blender)

    def shape() -> tuple[int, int]:
        picture = foreground_picture(blender)
        return picture.shape[0], picture.shape[1]

    assert shape() == (ROWS, COLUMNS)
    change_light(ledfx, rows=8)
    frame(blender)
    assert shape() == (8, 8)
    change_light(ledfx, rows=2, rotate=1)
    frame(blender)
    assert shape() == (2, 32)
    change_light(ledfx, grouping=2)
    assert len(frame(blender)) == 32
    assert foreground.pixel_count == 32
    assert shape() == (2, 16)


def foreground_picture(blender: Blender) -> NDArray[np.uint8]:
    picture = blender.picture_of_part("foreground", blender.shape)
    assert picture is not None
    return np.asarray(picture)


def test_a_blender_of_lights_follows_other_rows(ledfx: MagicMock) -> None:
    blender = blender_on(ledfx)
    change_light(ledfx, rows=8)
    assert blender.shape == MatrixShape(8, 8)


@pytest.mark.parametrize("background", ["single_color", "plasma2d"])
@pytest.mark.parametrize("too_few", [{"rows": 100}, {"grouping": 32}])
def test_a_blender_with_fewer_pixels_than_rows_stays_lit(
    ledfx: MagicMock, too_few: dict[str, int], background: str
) -> None:
    blender = with_plain_parts(ledfx)
    # Behind the mask, but it has to be of the same size.
    blender.put_part("background", part(ledfx, background))
    change_light(ledfx, **too_few)
    assert np.all(frame(blender) == RED)


def test_the_rows_are_right_again_once_the_leds_are_back(ledfx: MagicMock) -> None:
    blender = with_plain_parts(ledfx)
    segments = light(ledfx).segments
    device, first, _last, invert = segments[0]
    light(ledfx).update_segments([[device, first, first + 1, invert]])
    assert np.all(frame(blender) == RED)
    light(ledfx).update_segments(segments)
    assert blender.shape == MatrixShape(ROWS, COLUMNS)


def test_a_blender_that_never_ran_takes_a_change_of_rows(ledfx: MagicMock) -> None:
    ledfx.effects.create(type="blender", ledfx=ledfx, config=cfg({})).set_init()


def test_parts_follow_the_frequencies_of_the_light(ledfx: MagicMock) -> None:
    blender = with_plain_parts(ledfx)
    heard = part(ledfx, "energy")
    assert isinstance(heard, AudioReactiveEffect)
    blender.put_part("mask", heard)
    heard._indexed_melbanks = MagicMock()

    change_light(ledfx, frequency_min=100, frequency_max=2000)

    assert heard._indexed_melbanks is None


def test_each_part_hears_the_music(ledfx: MagicMock) -> None:
    """And the Blender does not: its lock is held for as long as its three parts take
    to draw, so the sound of all lights would wait for that."""
    source = ledfx.audio_service.start_source()
    source.subscribe.reset_mock()
    blender = blender_on(ledfx)
    source.subscribe.assert_not_called()
    heard = part(ledfx, "energy")
    assert isinstance(heard, AudioReactiveEffect)

    blender.put_part("mask", heard)
    source.subscribe.assert_called_once_with(heard._audio_data_updated)

    blender.put_part("mask", None)
    source.unsubscribe.assert_called_with(heard._audio_data_updated)


def types_of_parts() -> list[str]:
    registry = EffectRegistry(fake_ledfx())
    return sorted(
        effect_type
        for effect_type, effect_class in registry.classes().items()
        if not issubclass(effect_class, EffectWithParts)
    )


def drawn_after_music(
    monkeypatch: pytest.MonkeyPatch, effect: Effect, draw: Effect
) -> None:
    """Play some noise to effect, drawing a frame of draw after each block."""
    player = Player()
    monkeypatch.setattr(player.source, "volume", player.volume)
    monkeypatch.setattr(player.source, "_audio_stream_active", True, raising=False)
    if isinstance(effect, AudioReactiveEffect):
        effect.audio = player.source
    rng = np.random.default_rng(0)
    for _ in range(4):
        player.play((0.1 * rng.standard_normal(HOP)).astype(np.float32))
        if isinstance(effect, AudioReactiveEffect):
            effect._audio_data_updated()
        step(effect)
        draw._render()
    player.source._invalidate_caches()


@pytest.mark.parametrize("effect_type", types_of_parts())
def test_every_effect_can_be_a_part(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    effect_type: str,
) -> None:
    blender = with_plain_parts(ledfx)
    source = ledfx.audio_service.start_source()
    source.min_volume = 0.2
    source.tempo_bpm.return_value = 120
    foreground = part(ledfx, effect_type)
    blender.put_part("foreground", foreground)

    drawn_after_music(monkeypatch, foreground, blender)

    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert foreground_picture(blender).shape == (ROWS, COLUMNS, 3)


@pytest.mark.parametrize(
    "settings",
    [{}, {"invert_mask": True}, {"mask_cutoff": 0.4}],
    ids=["plain", "inverted", "cut off"],
)
@pytest.mark.parametrize("turned", [0, 1])
def test_the_picture_is_that_of_three_lights(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    settings: dict[str, object],
    turned: int,
) -> None:
    """To the byte: a Blender with parts, and one of lights with the same effects.
    The clock stands still, as the text moves with time."""
    monkeypatch.setattr("ledfx.effects.timeit.default_timer", HandClock())
    change_light(ledfx, rotate=turned)
    chosen: dict[str, tuple[str, dict[str, object]]] = {
        "mask": (
            "gradient",
            {"gradient": "linear-gradient(90deg, #000 0%, #fff 100%)"},
        ),
        "foreground": ("texter2d", {"text": "Hello", "brightness": 0.7}),
        "background": ("gradient", {"mirror": True, "blur": 1.0, "brightness": 0.8}),
    }
    for name, (effect_type, of_part) in chosen.items():
        helper = add_virtual(
            ledfx, name, name, [["matrix", 0, ROWS * COLUMNS - 1, False]]
        )
        helper.replace_config(
            replace_model(helper.config, rows=ROWS, rotate=turned, max_brightness=1.0)
        )
        ledfx.virtuals.set_effect(VirtualId(name), effect_type, cfg(of_part))
        shown = helper.active_effect
        assert isinstance(shown, Effect)
        step(shown)
        shown._render()
        pixels = shown.get_pixels()
        assert pixels is not None
        helper.assembled_frame = np.clip(pixels, 0, 255)
    blender = blender_on(ledfx, **settings)
    for name in chosen:
        blender.put_part(name, part(ledfx, "another_light", virtual_id=name))
    of_lights = frame(blender).copy()

    blender = blender_on(ledfx, **settings)
    for name, (effect_type, of_part) in chosen.items():
        blender.put_part(name, part(ledfx, effect_type, **of_part))
    of_parts = frame(blender)

    assert len(np.unique(of_parts, axis=0)) > 4
    np.testing.assert_array_equal(of_parts, of_lights)
