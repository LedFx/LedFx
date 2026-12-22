"""Scan Multi: three scans, each driven by its own band."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects.scan_multi import Power, ScanMultiAudioEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

PIXELS = 100
FRAME_SECONDS = 0.1


def _positions_after_a_frame(lows: float, mids: float, high: float) -> list[float]:
    """Where each scan is one frame after the start, at the default settings."""
    settings = ScanMultiAudioEffect.config_model().model_validate({})
    effect = ScanMultiAudioEffect(fake_ledfx(), settings)
    effect.pixels = np.zeros((PIXELS, 3))
    effect.on_activate(PIXELS)
    effect.audio_data_updated(
        SimpleNamespace(
            lows_power=lambda: lows, mids_power=lambda: mids, high_power=lambda: high
        )
    )
    effect.passed = FRAME_SECONDS
    effect.render()
    return [effect.scans[band].scan_pos for band in Power]


def test_bands_of_equal_power_move_their_scans_equally() -> None:
    lows, mids, high = _positions_after_a_frame(0.5, 0.5, 0.5)

    # 50 % of the strip a second, times a power of 0.5 x 2 and a multiplier of 3
    assert lows == pytest.approx(15.0)
    assert mids == pytest.approx(lows)
    assert high == pytest.approx(lows)


def test_a_silent_band_stops_only_its_own_scan() -> None:
    lows, mids, high = _positions_after_a_frame(0.0, 0.5, 0.25)

    assert lows == 0.0
    assert mids == pytest.approx(15.0)
    assert high == pytest.approx(7.5)
