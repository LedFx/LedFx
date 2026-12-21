"""The gain path at the highest peak_isolation: loud bands must not overflow.

peak_isolation 0.99 raises the band energies to the power 127, and the types
whose bands are scaled to one height read energies in the hundreds on ordinary
music. Past 263 the power is more than a float holds: the gain became infinite
and the bands NaN, and both stayed so.
"""

import aubio
import numpy as np
import pytest

from ledfx.effects import fast_blur_array
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import FFT_SIZE, Melbank

OVERFLOWING_TYPES = ("mel", "htk", "triangle", "bark", "scott")


def _melbank(coeffs_type: str, normalization: str = "gain") -> Melbank:
    return Melbank(
        None,
        {
            "samples": 24,
            "peak_isolation": 0.99,
            "coeffs_type": coeffs_type,
            "min_frequency": 20,
            "max_frequency": 15000,
            "normalization": normalization,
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


@pytest.mark.parametrize("coeffs_type", OVERFLOWING_TYPES)
def test_pcen_mode_takes_the_gain_path_without_the_overflow(coeffs_type: str) -> None:
    """normalization="pcen": each band reads the larger of the PCEN stage and
    the gain path, as the maths gives it when nothing overflows or is capped."""
    melbank, stage = _melbank(coeffs_type, "pcen"), _melbank(coeffs_type, "pcen")
    frames = _spectra(128.0)
    energies = np.array(
        [np.array(stage.filterbank(f), dtype=np.float64) for f in frames]
    )
    with np.errstate(over="ignore"):
        assert np.isinf(energies.max() ** melbank.power_factor)
    # The gain divides the level out, so in units of the loudest energy the
    # gain path reads the same and cannot overflow.
    powered = (energies / energies.max()) ** melbank.power_factor
    gain = ExpFilter(alpha_decay=0.01, alpha_rise=0.99)
    smoothing = ExpFilter(alpha_decay=0.7, alpha_rise=0.99)
    pcen, pcen_stage = stage._pcen, np.zeros(24)
    assert pcen is not None
    reading = np.zeros(24)
    expected: list[np.ndarray] = []
    for frame, bands in zip(frames, powered, strict=True):
        stage._normalize_pcen(pcen, stage.filterbank(frame), pcen_stage)
        gain_path = bands / gain.update(np.max(fast_blur_array(bands, sigma=1.0)))
        np.maximum(pcen_stage, gain_path, out=reading)
        reading[:] = smoothing.update(reading)
        expected.append(reading.copy())

    bands = _bands(melbank, frames)[:, :24]

    np.testing.assert_allclose(bands, np.array(expected), rtol=1e-6, atol=1e-9)
