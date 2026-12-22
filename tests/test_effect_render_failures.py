"""Every effect type draws frames without a render failure.

Virtual.draw_frame logs and swallows exceptions from a frame ("frame render
failed"), so an effect crashing on every frame passes checks that only set
it and read its config back, as the live all_effects cases do. Drive the real
draw_frame a few times per effect type, in-process, and assert no render
failure was logged. Temporal effects draw through step() instead, which
swallows in the same way ("a step failed"): step those directly, too.
"""

import logging
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import EffectRegistry
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualIdStr("dj bird")
EFFECT_TYPES = sorted(EffectRegistry(fake_ledfx()).types())
FRAMES = 3
# Captured at import, before running_core replaces Virtual.draw_frame with a
# no-op for its own tests: these tests drive the real frame path themselves.
REAL_DRAW_FRAME = Virtual.draw_frame


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _draw_frames(virtual: Virtual, frames: int = FRAMES) -> None:
    effect = virtual.active_effect
    if isinstance(effect, TemporalEffect):
        # The drawing thread steps these, and may already have logged (and
        # throttled) a failure before this test looks: re-arm its log so the
        # steps below are the ones judged here.
        effect._step_error_logged_at = float("-inf")
        for _ in range(frames):
            effect.step()
    for _ in range(frames):
        REAL_DRAW_FRAME(virtual)


def _render_failures(caplog: pytest.LogCaptureFixture) -> list[str]:
    markers = ("frame render failed", "a step failed")
    return [
        record.getMessage()
        for record in caplog.records
        if any(marker in record.getMessage() for marker in markers)
    ]


@pytest.mark.parametrize("effect_type", EFFECT_TYPES)
def test_effect_renders_without_frame_failures(
    effect_type: str, core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    core.virtuals.set_effect(BIRD, effect_type, PluginConfig.model_validate({}))
    virtual = core.virtuals.get_or_raise(BIRD)
    assert virtual.active_effect is not None
    device = core.devices.get("strip")
    assert device is not None
    frames_before = device.frames

    with caplog.at_level(logging.DEBUG):
        _draw_frames(virtual)

    assert _render_failures(caplog) == []
    assert device.frames > frames_before  # frames really were drawn and sent


def test_a_crashing_render_is_reported_as_a_frame_failure(
    core: MagicMock, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check above has teeth: a render that raises is logged as a frame
    failure, which is exactly the record it asserts absent."""
    core.virtuals.set_effect(BIRD, "rainbow", PluginConfig.model_validate({}))
    virtual = core.virtuals.get_or_raise(BIRD)
    effect = virtual.active_effect
    assert effect is not None

    def crash(self: object) -> None:
        raise RuntimeError("simulated render crash")

    monkeypatch.setattr(type(effect), "render", crash)

    with caplog.at_level(logging.DEBUG, logger="ledfx.virtuals"):
        _draw_frames(virtual)

    assert _render_failures(caplog) != []


def test_a_crashing_step_is_reported_as_a_step_failure(
    core: MagicMock, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Temporal effects draw through step(): a crashing effect_loop is
    logged there, and the per-type check above asserts it absent."""
    core.virtuals.set_effect(BIRD, "rainbow", PluginConfig.model_validate({}))
    virtual = core.virtuals.get_or_raise(BIRD)
    effect = virtual.active_effect
    assert isinstance(effect, TemporalEffect)

    def crash(self: object) -> None:
        raise RuntimeError("simulated step crash")

    monkeypatch.setattr(type(effect), "effect_loop", crash)

    with caplog.at_level(logging.DEBUG, logger="ledfx.effects.temporal"):
        _draw_frames(virtual)

    assert any("a step failed" in message for message in _render_failures(caplog))
