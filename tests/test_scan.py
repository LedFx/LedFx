"""Scan takes new settings while it runs."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects.scan import ScanAudioEffect
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualIdStr("dj bird")  # 50 pixels


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _lit(effect: ScanAudioEffect) -> list[int]:
    effect.audio_data_updated(SimpleNamespace(lows_power=lambda: 0.0))  # stands still
    effect._render()
    assert effect.pixels is not None
    return np.flatnonzero(effect.pixels.any(axis=1)).tolist()


def test_a_running_scan_takes_a_new_width_and_count(core: MagicMock) -> None:
    settings = {"scan_width": 10, "color_intensity": False}
    core.virtuals.set_effect(BIRD, "scan", PluginConfig.model_validate(settings))
    effect = core.virtuals.get_or_raise(BIRD).active_effect
    assert isinstance(effect, ScanAudioEffect)
    assert _lit(effect) == [0, 1, 2, 3, 4]

    effect.update_config({"scan_width": 8, "count": 2})

    assert _lit(effect) == [0, 1, 25, 26]
