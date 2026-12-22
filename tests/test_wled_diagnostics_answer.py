"""An effect with diagnostics on asks its WLED about itself once a second, and
the answer can come after the effect has stopped."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects.utils.logsec_helper import LogSecHelper
from tests.test_utilities.virtuals_core import cfg, running_core

STRIP = VirtualIdStr("dj bird")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def diagnostics(ledfx: MagicMock) -> LogSecHelper:
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({"diag": True}), fallback=None)
    return ledfx.virtuals.get_or_raise(STRIP).active_effect.logsec


def test_the_answer_is_kept_while_the_effect_runs(ledfx: MagicMock) -> None:
    helper = diagnostics(ledfx)
    helper.handle_info_response({"name": "Shelf", "leds": {"fps": 42}})
    assert (helper.phy.name, helper.phy.fps) == ("Shelf", 42)


def test_an_answer_after_the_effect_stopped_is_dropped(ledfx: MagicMock) -> None:
    helper = diagnostics(ledfx)
    ledfx.virtuals.get_or_raise(STRIP).clear_active_effect()

    helper.handle_info_response({"name": "Shelf", "leds": {"fps": 42}})

    assert helper.phy.name is None
