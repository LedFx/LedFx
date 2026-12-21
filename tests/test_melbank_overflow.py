"""Gain mode at the highest peak_isolation: loud bands must not overflow.

peak_isolation 0.99 raises the band energies to the power 127, and the types
whose bands are scaled to one height read energies in the hundreds on ordinary
music. Past 263 the power is more than a float holds: the gain became infinite
and the bands NaN, and both stayed so.
"""

import aubio
import numpy as np
import pytest

from ledfx.effects.melbank import FFT_SIZE, Melbank

OVERFLOWING_TYPES = ("mel", "htk", "triangle", "bark", "scott")


def _melbank(coeffs_type: str) -> Melbank:
    return Melbank(
        None,
        {
            "samples": 24,
            "peak_isolation": 0.99,
            "coeffs_type": coeffs_type,
            "min_frequency": 20,
            "max_frequency": 15000,
        },
    )


def _spectra(level: float) -> list[aubio.cvec]:
    """Music that gets louder for 20 blocks, then falls by 20 dB for 40."""
    rng = np.random.default_rng(4)
    frames: list[aubio.cvec] = []
    for loudness in [*np.linspace(0.2, 1.0, 20), *[0.1] * 40]:
        frame = aubio.cvec(FFT_SIZE)
        norm = loudness * rng.random(FFT_SIZE // 2 + 1)
        frame.norm[:] = level * norm.astype(np.float32)
        frames.append(frame)
    return frames


def _bands(melbank: Melbank, frames: list[aubio.cvec]) -> np.ndarray:
    out, filtered = np.zeros(24), np.zeros(24)
    bands: list[np.ndarray] = []
    for frame in frames:
        melbank(frame, out, filtered)
        bands.append(np.concatenate([out, filtered]))
    return np.array(bands)


@pytest.mark.parametrize("coeffs_type", OVERFLOWING_TYPES)
def test_loud_music_reads_as_the_same_music_quieter(coeffs_type: str) -> None:
    """The gain divides the level out, so music that overflows the power gives
    the bands, during it and after it, that it gives 42 dB lower."""
    quiet, loud = _melbank(coeffs_type), _melbank(coeffs_type)
    expected = _bands(quiet, _spectra(1.0))
    bands = _bands(loud, _spectra(128.0))

    # Only the loud one would have overflowed.
    loudest = float(np.max(quiet.filterbank(_spectra(1.0)[19])))
    with np.errstate(over="ignore"):
        assert np.isfinite(np.float64(loudest) ** quiet.power_factor)
        assert np.isinf(np.float64(128.0 * loudest) ** quiet.power_factor)
    assert expected.max() > 0.5
    np.testing.assert_allclose(bands, expected, rtol=1e-6, atol=1e-9)
