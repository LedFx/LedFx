"""The filter that balances lows against highs ahead of the melbanks."""

import numpy as np
import pytest

from ledfx.effects.audio import pre_emphasis_filter
from ledfx.effects.melbank import MIC_RATE

FREQUENCIES_HZ = (50, 200, 700, 2000, 10000)
HIGH_PASS_DB = (-32.0, -20.0, -9.6, -3.0, -0.1)
SHELF_DB = (-9.0, -8.7, -6.5, -2.4, 0.0)


def response_db(coeffs_type: str) -> np.ndarray:
    """The filter's gain at FREQUENCIES_HZ, from its impulse response."""
    impulse = np.zeros(MIC_RATE, np.float32)
    impulse[0] = 1.0
    gains = np.abs(np.fft.rfft(pre_emphasis_filter(coeffs_type)(impulse)))
    return 20 * np.log10(gains[list(FREQUENCIES_HZ)])


@pytest.mark.parametrize(
    ("coeffs_type", "expected_db"),
    [
        ("matt_mel", HIGH_PASS_DB),
        ("scott_mel", HIGH_PASS_DB),
        ("mel", SHELF_DB),
        ("htk", SHELF_DB),
        ("triangle", SHELF_DB),
        ("bark", SHELF_DB),
        ("scott", SHELF_DB),
    ],
)
def test_the_curve_for_each_filterbank(
    coeffs_type: str, expected_db: tuple[float, ...]
) -> None:
    np.testing.assert_allclose(response_db(coeffs_type), expected_db, atol=0.1)
