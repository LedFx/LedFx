"""Optional PCEN melbank normalisation (melbanks.normalization = "pcen")."""

import json
import logging
import os
import shutil
import tracemalloc
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aubio
import numpy as np
import pytest
from aiohttp import web
from pydantic import ValidationError

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.models import AudioConfig, MelbanksConfig
from ledfx.configuration.store import ConfigStore
from ledfx.effects import fast_blur_array
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import (
    FFT_SIZE,
    MIC_RATE,
    PCEN_MAX_VALUE,
    Melbank,
    Melbanks,
    _Pcen,
)
from tests.test_utilities.fake_ledfx import fake_ledfx

HAS_PCEN = hasattr(aubio, "pcen")
needs_pcen = pytest.mark.skipif(
    not HAS_PCEN, reason="aubio-ledfx without pcen (needs 0.5.0+)"
)
HOP = MIC_RATE // AudioConfig().sample_rate
CONFIGS = os.path.join(os.path.dirname(__file__), "configs")


def _melbank(**config: object) -> Melbank:
    return Melbank(
        None,
        {
            "samples": 24,
            "peak_isolation": 0.4,
            "coeffs_type": "matt_mel",
            "min_frequency": 20,
            "max_frequency": 15000,
            **config,
        },
    )


def _melbanks(melbanks: dict[str, object] | None = None):
    ledfx = fake_ledfx({"melbanks": melbanks or {}})
    audio = SimpleNamespace(_config=AudioConfig(min_volume=0.3))
    return ledfx, Melbanks(ledfx, audio, ledfx.config.melbanks.model_dump())


def _biquad(
    coeffs: tuple[float, float, float, float, float],
) -> Callable[[np.ndarray], np.ndarray]:
    biquad = aubio.digital_filter(3)  # pyrefly: ignore[missing-attribute]
    biquad.set_biquad(*coeffs)
    return biquad


def _spectrum(norm: np.ndarray) -> object:
    frame = aubio.cvec(FFT_SIZE)  # pyrefly: ignore[missing-attribute]
    frame.norm[:] = norm.astype(np.float32)
    return frame


def _pcen(melbank: Melbank) -> _Pcen:
    assert melbank._pcen is not None
    return melbank._pcen


def _frames(x: np.ndarray) -> Iterator[object]:
    """LedFx's analysis chain up to the melbanks: matt_mel pre-emphasis, pvoc."""
    pre_emphasis = _biquad((0.8268, -1.6536, 0.8268, -1.6536, 0.6536))
    pvoc = aubio.pvoc(FFT_SIZE, HOP)  # pyrefly: ignore[missing-attribute]
    for k in range(len(x) // HOP):
        yield pvoc(pre_emphasis(x[k * HOP : (k + 1) * HOP]))


def _run(melbank: Melbank, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = melbank._config.samples
    out, filtered = np.zeros(n), np.zeros(n)
    raw: list[np.ndarray] = []
    smooth: list[np.ndarray] = []
    for frame in _frames(x):
        melbank(frame, out, filtered)
        raw.append(out.copy())
        smooth.append(filtered.copy())
    return np.array(raw).T, np.array(smooth).T


# 4th-order Butterworth high-pass at 6 kHz (scipy.signal.butter(4, 6000, "hp",
# fs=30000, output="sos")) as two biquads: b0, b1, b2, a1, a2.
_HAT_HIGHPASS = (
    (
        0.1671792686084899,
        -0.3343585372169798,
        0.1671792686084899,
        -0.32897567737095285,
        0.06458765491644297,
    ),
    (1.0, -2.0, 1.0, -0.4531195206523847, 0.4663255707632367),
)


def _drop_signal(seconds: float = 24.0) -> tuple[np.ndarray, list[float], list[float]]:
    """A pad, a kick every 0.5 s and hats between them; -30 dB from 8 s to 16 s."""
    rng = np.random.default_rng(1)
    t = np.arange(int(seconds * MIC_RATE)) / MIC_RATE
    pad = sum(
        0.3 / h * np.sin(2 * np.pi * f0 * h * t)
        for f0 in (110, 138.59, 164.81)
        for h in range(1, 9)
    )
    drums = np.zeros_like(t)
    kicks: list[float] = []
    hats: list[float] = []
    for t0 in np.arange(0.1, seconds, 0.5):
        i, n = int(t0 * MIC_RATE), int(0.3 * MIC_RATE)
        if i + n > len(t):
            break
        tt = np.arange(n) / MIC_RATE
        sweep = 45 * tt + 60 * 0.03 * (1 - np.exp(-tt / 0.03))
        drums[i : i + n] += 0.9 * np.sin(2 * np.pi * sweep) * np.exp(-tt / 0.12)
        kicks.append(float(t0))
        j, m = int((t0 + 0.25) * MIC_RATE), int(0.08 * MIC_RATE)
        if j + m < len(t):
            noise = rng.standard_normal(m).astype(np.float32)
            for coeffs in _HAT_HIGHPASS:
                noise = _biquad(coeffs)(noise)
            drums[j : j + m] += 0.25 * noise * np.exp(-np.arange(m) / MIC_RATE / 0.025)
            hats.append(float(t0 + 0.25))
    gain = np.where((t >= 8) & (t < 16), 10 ** (-30 / 20), 1.0)
    return ((pad + drums) * gain * 0.5).astype(np.float32), kicks, hats


def _levels_after_drop(out: np.ndarray) -> list[float]:
    """Mean band level 1, 3 and 6 s after the drop, over the mean before it."""
    t = (np.arange(out.shape[1]) + 1) * HOP / MIC_RATE
    mean = out.mean(0)
    before = mean[(t >= 3) & (t < 8)].mean()
    levels = []
    for d in (1, 3, 6):
        i = int(np.argmin(np.abs(t - (8 + d))))
        levels.append(float(mean[i - 2 : i + 3].mean() / before))
    return levels


# --- configuration ---------------------------------------------------------


def test_default_is_the_gain_normalisation():
    config = MelbanksConfig()

    assert config.normalization == "gain"
    assert config.pcen_time_constant == 0.4
    for proc in _melbanks()[1].melbank_processors:
        assert (proc.normalization, proc._pcen) == ("gain", None)


def test_settings_are_validated():
    assert MelbanksConfig(pcen_time_constant="1.5").pcen_time_constant == 1.5
    for bad in (
        {"normalization": "loudness"},
        {"pcen_time_constant": 0},
        {"pcen_time_constant": float("nan")},
        {"pcen_time_constant": 11},
    ):
        with pytest.raises(ValidationError):
            MelbanksConfig.model_validate(bad)


def test_old_config_loads_with_gain_and_its_values(tmp_path: Path):
    """A config saved before these settings existed loads unchanged, with gain."""
    old_config = os.path.join(CONFIGS, "hammer_test.json")
    shutil.copy(old_config, os.path.join(tmp_path, "config.json"))
    with open(old_config, encoding="utf-8") as file:
        old = json.load(file)["melbanks"]

    store = ConfigStore.load(str(tmp_path))

    assert store.error is None
    dumped = store.data.melbanks.model_dump(mode="json")
    assert {k: dumped[k] for k in old} == old
    assert (dumped["normalization"], dumped["pcen_time_constant"]) == ("gain", 0.4)


def test_global_settings_are_not_persisted_per_melbank():
    ledfx, melbanks = _melbanks({"normalization": "pcen", "pcen_time_constant": 1})

    for proc in melbanks.melbank_processors:
        assert proc._config.normalization == "pcen"
        assert proc._config.pcen_time_constant == 1
    for entry in ledfx.config.melbank_collection:
        assert set(entry.config.model_dump()) == {
            "name",
            "min_frequency",
            "max_frequency",
        }


async def test_api_sets_normalisation_and_rebuilds_the_melbanks():
    """PUT /api/config {"melbanks": {...}} is how a user switches it on."""
    ledfx, melbanks = _melbanks()
    ledfx.hosts = list[str]()
    ledfx.audio = SimpleNamespace(melbanks=melbanks)
    request = MagicMock(spec=web.Request, method="PUT")
    request.json = AsyncMock(
        return_value={"melbanks": {"normalization": "pcen", "pcen_time_constant": 0.8}}
    )

    response = await ConfigEndpoint(ledfx).put(request)

    assert json.loads(response.text or "")["status"] == "success"
    assert ledfx.config.melbanks.normalization == "pcen"
    assert melbanks.melbanks_config.pcen_time_constant == 0.8
    expected = "pcen" if HAS_PCEN else "gain"
    assert {p.normalization for p in melbanks.melbank_processors} == {expected}
    ledfx.config_store.request_save.assert_called_once()


def test_gain_path_is_unchanged():
    """normalization="gain" computes exactly what melbank.py did before PCEN."""
    melbank = _melbank()
    gain = ExpFilter(alpha_decay=0.01, alpha_rise=0.99)
    smoothing = ExpFilter(alpha_decay=0.7, alpha_rise=0.99)
    common = ExpFilter(alpha_decay=0.99, alpha_rise=0.01)
    diff = ExpFilter(alpha_decay=0.15, alpha_rise=0.99)
    rng = np.random.default_rng(2)
    out, filtered = np.zeros(24), np.zeros(24)
    expected, expected_filtered = np.zeros(24), np.zeros(24)
    for _ in range(50):
        frame = _spectrum(rng.random(FFT_SIZE // 2 + 1))
        # melbank.py's __call__ before normalization existed, line for line
        # (with #2179's guard against a zero gain).
        expected[:] = melbank.filterbank(frame)
        np.power(expected, melbank.power_factor, out=expected)
        gain.update(np.max(fast_blur_array(expected, sigma=1.0)))
        assert gain.value is not None
        if gain.value > 0:
            expected /= gain.value
        expected[:] = smoothing.update(expected)
        common.update(expected)
        expected_filtered[:] = diff.update(expected - common.value)

        melbank(frame, out, filtered)

        np.testing.assert_array_equal(out, expected)
        np.testing.assert_array_equal(filtered, expected_filtered)


# --- aubio-ledfx without pcen ----------------------------------------------


def test_pcen_falls_back_to_gain_without_aubio_pcen(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.delattr(aubio, "pcen", raising=False)
    monkeypatch.setattr(Melbank, "_pcen_fallback_warned", False)
    caplog.set_level(logging.WARNING, logger="ledfx.effects.melbank")

    ledfx, melbanks = _melbanks({"normalization": "pcen"})
    melbanks.update_config(ledfx.config.melbanks.model_dump())

    # The setting is kept, so it applies once aubio-ledfx is upgraded.
    assert ledfx.config.melbanks.normalization == "pcen"
    for proc in melbanks.melbank_processors:
        assert (proc.normalization, proc._pcen) == ("gain", None)
    warnings = [r for r in caplog.records if "pcen" in r.getMessage()]
    assert len(warnings) == 1
    assert "aubio-ledfx 0.5.0" in warnings[0].getMessage()

    x = _drop_signal(2.0)[0]
    np.testing.assert_array_equal(
        _run(_melbank(normalization="pcen"), x)[0], _run(_melbank(), x)[0]
    )


# --- with aubio.pcen ---------------------------------------------------------


@needs_pcen
def test_pcen_uses_the_audio_frame_rate_and_time_constant():
    audio = SimpleNamespace(_config=AudioConfig(sample_rate=120))
    melbank = Melbank(
        audio,
        {
            "samples": 24,
            "peak_isolation": 0.4,
            "coeffs_type": "matt_mel",
            "normalization": "pcen",
            "pcen_time_constant": 1.5,
        },
    )

    assert melbank.normalization == "pcen"
    assert (_pcen(melbank).n_channels, _pcen(melbank).hop_size) == (24, MIC_RATE // 120)
    assert _pcen(melbank).samplerate == MIC_RATE
    assert _pcen(melbank).get_time_constant() == pytest.approx(1.5)


@needs_pcen
@pytest.mark.parametrize(("coeffs_type", "samples"), [("slaney", 40), ("fixed", 8)])
def test_pcen_matches_the_band_count(coeffs_type: str, samples: int):
    melbank = _melbank(coeffs_type=coeffs_type, normalization="pcen")

    assert _pcen(melbank).n_channels == samples
    _run(melbank, _drop_signal(1.0)[0])


@needs_pcen
def test_melbanks_switch_normalisation_live():
    ledfx, melbanks = _melbanks()

    melbanks.update_config(
        {**ledfx.config.melbanks.model_dump(), "normalization": "pcen"}
    )
    assert all(p._pcen is not None for p in melbanks.melbank_processors)
    melbanks.update_config(
        {**ledfx.config.melbanks.model_dump(), "normalization": "gain"}
    )
    assert all(p._pcen is None for p in melbanks.melbank_processors)


@needs_pcen
def test_pcen_recovers_after_a_30db_drop():
    """The gain stage needs seconds to recover from a -30 dB drop; PCEN does not.

    With peak_isolation 0 the output is PCEN's own (scaled): about 27%, 111%
    and 113% of the level before the drop at 1, 3 and 6 s. The gain path stays
    under 1% for 3 s.
    """
    x = _drop_signal()[0]

    gain = _levels_after_drop(_run(_melbank(peak_isolation=0.4), x)[0])
    linear = _levels_after_drop(
        _run(_melbank(normalization="pcen", peak_isolation=0.0), x)[0]
    )
    default = _levels_after_drop(_run(_melbank(normalization="pcen"), x)[0])

    assert gain[1] < 0.02 and gain[2] < 0.1
    assert linear[0] > 0.15 and min(linear[1:]) > 0.9
    # The peak_isolation power deepens the dip but not the recovery.
    assert default[0] > 10 * gain[0] and min(default[1:]) > 0.8


def _peaks_at(out: np.ndarray, bands: np.ndarray, times: list[float]) -> float:
    """Mean over the onsets in 3-8 s of the loudest of these bands just after."""
    t = (np.arange(out.shape[1]) + 1) * HOP / MIC_RATE
    frames = [int(np.argmin(np.abs(t - s - 0.07))) for s in times if 3 < s < 8]
    return float(np.mean([out[bands, f].max() for f in frames]))


@needs_pcen
def test_pcen_keeps_high_bands_and_the_value_range():
    """Hats reach the kick's level in their own bands, and values stay in the
    range effects get from the gain path."""
    x, kicks, hats = _drop_signal()
    gain = _melbank()
    out = _run(gain, x)[0]
    high = gain.melbank_frequencies > 5000
    low = gain.melbank_frequencies < 120
    assert _peaks_at(out, high, hats) / _peaks_at(out, low, kicks) < 0.3

    out, filtered = _run(_melbank(normalization="pcen"), x)

    assert _peaks_at(out, high, hats) / _peaks_at(out, low, kicks) > 1
    assert np.isfinite(out).all() and np.isfinite(filtered).all()
    assert out.min() >= 0 and out.max() <= PCEN_MAX_VALUE
    assert filtered.max() <= PCEN_MAX_VALUE
    t = (np.arange(out.shape[1]) + 1) * HOP / MIC_RATE
    loud = out[:, (t >= 3) & (t < 8)]
    assert 0.3 < np.percentile(loud, 99) < 1.5
    assert np.median(loud) < 0.2


@needs_pcen
@pytest.mark.parametrize("peak_isolation", [0.0, 0.4, 0.99])
def test_pcen_stays_finite_at_any_peak_isolation(peak_isolation: float):
    melbank = _melbank(normalization="pcen", peak_isolation=peak_isolation)
    rng = np.random.default_rng(3)
    out, filtered = np.zeros(24), np.zeros(24)
    for scale in (1e-6, 1e3, 1e-6, 1e6):  # silence, loud, silence, very loud
        frame = _spectrum(rng.random(FFT_SIZE // 2 + 1) * scale)
        melbank(frame, out, filtered)
        assert np.isfinite(out).all()
        assert 0 <= out.min() and out.max() == pytest.approx(min(out.max(), 2.5))


def _traced(stage: Callable[..., None], *args: object) -> tuple[int, int]:
    """Bytes traced above the start over 1000 calls: (peak, still held)."""
    for _ in range(10):
        stage(*args)
    tracemalloc.start()
    try:
        stage(*args)
        tracemalloc.reset_peak()
        start = tracemalloc.get_traced_memory()[0]
        for _ in range(1000):
            stage(*args)
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak - start, current - start


def _no_op(pcen: _Pcen, energies: np.ndarray, out: np.ndarray) -> None:
    """The measuring loop alone: on Python 3.11-3.13 its own ints show up as
    about 120 bytes of peak and 32 held, on 3.14 as nothing."""


@needs_pcen
def test_pcen_stage_allocates_nothing_per_frame():
    """The audio callback runs this per frame: buffers are made once.

    It must trace no more than a function that does nothing; one temporary
    array, even 0-d, would add at least 50 bytes to the peak.
    """
    melbank = _melbank(normalization="pcen")
    pcen = _pcen(melbank)
    energies = melbank.filterbank(_spectrum(np.random.default_rng(4).random(2049)))
    out = np.zeros(24)

    stage = _traced(melbank._normalize_pcen, pcen, energies, out)
    baseline = _traced(_no_op, pcen, energies, out)

    assert stage[0] <= baseline[0] and stage[1] <= baseline[1]
