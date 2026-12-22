"""A melbank band with no FFT bin in it is filled, and nothing divides 0 by 0.

aubio-ledfx (0.5.0 on) builds a triangle too narrow to hold an FFT bin as
all zeros, as librosa does. At LedFx's settings (30 kHz, FFT 4096, bins
7.3 Hz apart) the 20-350 Hz bank has such bands at 64 and 100 samples.
"""

import aubio
import numpy as np
import pytest

from ledfx.effects import melbank as melbank_module
from ledfx.effects.melbank import FFT_SIZE, MEL_MAX_FREQS, Melbank, fill_empty_bands

# aubio warns of band edges that it can't use.
pytestmark = pytest.mark.filterwarnings("error:AUBIO WARNING")

HOP = 500  # MIC_RATE // the default 60 Hz audio frame rate
COEFFS_TYPES = (
    "matt_mel",
    "triangle",
    "bark",
    "mel",
    "htk",
    "scott",
    "scott_mel",
    "slaney",
    "fixed",
    "fixed_simple",
)
PEAK_NORMALISED = ("triangle", "bark", "mel", "htk", "slaney", "fixed", "fixed_simple")


def _melbank(
    coeffs_type: str, samples: int, max_frequency: int, peak_isolation: float = 0.4
) -> Melbank:
    return Melbank(
        None,
        {
            "samples": samples,
            "peak_isolation": peak_isolation,
            "coeffs_type": coeffs_type,
            "min_frequency": 20,
            "max_frequency": max_frequency,
        },
    )


def _run(melbank: Melbank, signal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Feed signal through pvoc and the melbank; return both outputs per frame."""
    pvoc = aubio.pvoc(FFT_SIZE, HOP)
    n = melbank._config.samples
    filter_banks, filtered = np.zeros(n), np.zeros(n)
    raw: list[np.ndarray] = []
    smoothed: list[np.ndarray] = []
    for start in range(0, len(signal), HOP):
        melbank(pvoc(signal[start : start + HOP]), filter_banks, filtered)
        raw.append(filter_banks.copy())
        smoothed.append(filtered.copy())
    return np.array(raw), np.array(smoothed)


def _noise(seconds: float, rng: np.random.Generator, level: float = 0.1) -> np.ndarray:
    return (level * rng.standard_normal(int(30000 * seconds))).astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(30000 * seconds), dtype=np.float32)


@pytest.fixture
def filled_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Record the rows fill_empty_bands fills for each melbank built."""
    calls: list[tuple[np.ndarray, np.ndarray]] = []

    def spy(coeffs: np.ndarray) -> np.ndarray:
        before = coeffs.copy()
        rows = fill_empty_bands(coeffs)
        calls.append((before, rows))
        return rows

    monkeypatch.setattr(melbank_module, "fill_empty_bands", spy)
    return calls


def test_fill_empty_bands_interpolates_between_neighbours():
    coeffs = np.zeros((6, 4), dtype=np.float32)
    coeffs[1] = [0, 1, 0, 0]
    coeffs[4] = [0, 0, 0, 2]

    filled = fill_empty_bands(coeffs)

    assert filled.tolist() == [0, 2, 3, 5]
    np.testing.assert_allclose(coeffs[0], [0, 1, 0, 0])  # below the first: a copy
    np.testing.assert_allclose(coeffs[2], [0, 2 / 3, 0, 2 / 3])
    np.testing.assert_allclose(coeffs[3], [0, 1 / 3, 0, 4 / 3])
    np.testing.assert_allclose(coeffs[5], [0, 0, 0, 2])  # above the last: a copy


def test_fill_empty_bands_leaves_full_and_all_empty_banks_alone():
    full = np.eye(3, dtype=np.float32)
    empty = np.zeros((3, 4), dtype=np.float32)

    assert len(fill_empty_bands(full)) == 0
    assert len(fill_empty_bands(empty)) == 0
    np.testing.assert_array_equal(full, np.eye(3))
    assert not empty.any()


@pytest.mark.parametrize("max_frequency", MEL_MAX_FREQS)
@pytest.mark.parametrize("samples", [24, 64, 100])
@pytest.mark.parametrize("coeffs_type", COEFFS_TYPES)
def test_every_band_is_finite_and_live(
    coeffs_type: str, samples: int, max_frequency: int
):
    """No coefficient is NaN, no band is all zeros, and the output stays finite
    through noise, silence and noise again."""
    melbank = _melbank(coeffs_type, samples, max_frequency)
    coeffs = melbank.filterbank.get_coeffs()

    assert np.isfinite(coeffs).all()
    assert (coeffs.max(axis=-1) > 0).all()
    if coeffs_type in PEAK_NORMALISED:
        # 1 for a band of its own; a filled band peaks between its neighbours
        assert (coeffs.max(axis=-1) <= 1 + 1e-6).all()

    rng = np.random.default_rng(samples)
    raw, smoothed = _run(
        melbank, np.concatenate([_noise(2, rng), _silence(1), _noise(1, rng)])
    )

    assert np.isfinite(raw).all()
    assert np.isfinite(smoothed).all()
    assert raw[-30:].max() > 0  # the bank came back after the silence


@pytest.mark.parametrize("samples", [24, 32, 48])
@pytest.mark.parametrize("coeffs_type", COEFFS_TYPES[:7])
def test_no_band_is_filled_at_the_usual_sizes(
    filled_rows: list[tuple[np.ndarray, np.ndarray]], coeffs_type: str, samples: int
):
    """At 48 bands or fewer every band of the three default banks holds a bin,
    so the coefficients are exactly what they were before."""
    for max_frequency in MEL_MAX_FREQS:
        coeffs = _melbank(coeffs_type, samples, max_frequency).filterbank.get_coeffs()
        if coeffs_type in PEAK_NORMALISED:
            np.testing.assert_allclose(coeffs.max(axis=-1), 1, rtol=1e-6)

    assert [len(rows) for _, rows in filled_rows] == [0, 0, 0]


def test_a_filled_band_reads_between_its_neighbours(
    filled_rows: list[tuple[np.ndarray, np.ndarray]],
):
    """scott builds its own matrix in LedFx, so at 100 bands the 20-350 Hz bank
    has empty bands with every aubio-ledfx release."""
    melbank = _melbank("scott", 100, 350)
    ((before, rows),) = filled_rows
    coeffs = melbank.filterbank.get_coeffs()
    live = np.flatnonzero(before.max(axis=-1) > 0)

    assert len(rows) > 0
    for row in rows:
        low, high = live[live < row][-1], live[live > row][0]
        t = (row - low) / (high - low)
        np.testing.assert_allclose(
            coeffs[row], (1 - t) * before[low] + t * before[high], atol=1e-7
        )


@pytest.mark.parametrize("peak_isolation", [0.0, 0.4, 0.99])
def test_silence_from_the_first_frame_stays_finite(peak_isolation: float):
    """The shared gain starts at the first frame's peak. Silence made it 0, and
    0 / 0 left NaN in the smoothing filters for good."""
    melbank = _melbank("matt_mel", 24, 350, peak_isolation)
    rng = np.random.default_rng(0)

    raw, smoothed = _run(melbank, np.concatenate([_silence(0.5), _noise(1, rng)]))

    assert np.isfinite(raw).all()
    assert np.isfinite(smoothed).all()
    assert not raw[:15].any()
    assert raw[-30:].max() > 0
