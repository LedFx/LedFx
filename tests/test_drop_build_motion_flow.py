"""Drop Pulse's motion_flow build style: what is its own. What it shares with
every style (the flash limit, a drop brighter than the build) is in
tests/test_drop_builds.py."""

from types import SimpleNamespace

import numpy as np
import pytest

from tests.drop_pulse_helpers import (
    BREAKDOWN,
    RISING,
    banded_melbank,
    flat_melbank,
    make_data,
    make_effect,
    play,
    run,
)

BEAT = 30  # audio blocks: 120 bpm


def _effect(monkeypatch: pytest.MonkeyPatch, n: int = 256) -> SimpleNamespace:
    return make_effect(monkeypatch, n, build_style="motion_flow")


def _breakdown(i: int) -> SimpleNamespace:
    return make_data(BREAKDOWN, beat=i % BEAT == 0)


def _build(i: int) -> SimpleNamespace:
    return make_data(RISING, beat=i % BEAT == 0)


def _level(px: np.ndarray) -> np.ndarray:
    return px.max(-1) / 255.0


def test_the_waves_run_in_from_the_ends_to_the_middle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    play(effect, 4 * BEAT + BEAT // 2, _breakdown)
    before = _level(effect.pixels)[:128]
    run(effect, make_data(BREAKDOWN), 6)
    after = _level(effect.pixels)[:128]
    # the first half of the strip: the middle is at its high end
    shifts = range(-12, 13)
    fit = [np.corrcoef(np.roll(before, k)[12:-12], after[12:-12])[0, 1] for k in shifts]
    assert shifts[int(np.argmax(fit))] > 0


def test_the_waves_move_on_every_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    """Between audio blocks too: LedFx draws more often than they come."""
    effect = _effect(monkeypatch)
    frames = np.array(play(effect, 4 * BEAT, _breakdown, fps=120), dtype=float)
    steps = np.abs(np.diff(frames[120:], axis=0)).mean(axis=(1, 2))
    assert steps.min() > 0.1


def test_a_build_winds_the_waves_up_into_the_middle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    calm = np.array(play(effect, 4 * BEAT, _breakdown))[-BEAT:]
    calm_rate = effect.style.rate
    wound = np.array(play(effect, 60 * BEAT, _build))[-BEAT:]
    assert effect.style.wind > 0.95
    assert effect.style.rate > 2 * calm_rate  # faster
    assert _level(calm)[:, 24:40].max() > 0.3  # near the ends before the build,
    assert _level(wound)[:, :64].max() < 0.01  # and only in the middle after it
    assert _level(wound)[:, 118:138].max() > 0.3
    # whiter: more of the least channel in the brightest LEDs
    white = [(px.min(-1)[px.max(-1) > 100] / 255).mean() for px in (calm, wound)]
    assert white[1] > white[0] + 0.1


def test_a_wound_up_build_holds_over_a_gap_before_the_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    play(effect, 60 * BEAT, _build)
    effect.style.wind = 1.0
    play(effect, 2 * 60, lambda i: make_data(None))
    assert effect.style.wind > 0.7


def test_louder_music_reaches_further_out(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _effect(monkeypatch)
    effect.melbank = flat_melbank(0.5)
    loud = np.array(play(effect, 4 * BEAT, _breakdown))[-BEAT:]
    effect.melbank = flat_melbank(0.05)
    soft = np.array(play(effect, 3 * BEAT, _breakdown))[-BEAT:]
    lit = [int((_level(px).max(0) > 0.05).sum()) for px in (loud, soft)]
    assert lit[0] > lit[1]


def test_the_waves_carry_their_colour_to_the_middle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    dark = np.r_[np.full(11, 0.2), np.full(21, 0.002)]
    play(effect, 2 * BEAT, _breakdown)  # an even sound first: colour is against it
    effect.melbank = banded_melbank(dark)
    play(effect, 5 * BEAT, _breakdown)
    effect.melbank = banded_melbank(dark[::-1])
    play(effect, 2 * BEAT, _breakdown)
    px = effect.pixels.astype(float)
    middle, edge = px[118:138].sum(0), px[16:40].sum(0)
    assert middle[0] > middle[1]  # still the purple that came in before
    assert edge[1] > edge[0]  # the bright sound's green-cyan, just come in


def test_the_strip_pulses_on_the_beat_and_is_dark_in_silence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    level = _level(np.array(play(effect, 8 * BEAT, _breakdown))).mean(1)
    beats = level[4 * BEAT :].reshape(-1, BEAT)
    assert (beats[:, :4].mean(1) > 1.3 * beats[:, -8:].mean(1)).mean() >= 0.5
    effect.melbank = flat_melbank(0.0)
    play(effect, 5 * 60, _breakdown)
    assert effect.pixels.max() < 1
