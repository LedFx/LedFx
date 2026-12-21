"""Optional PCEN melbank normalisation (melbanks.normalization = "pcen")."""

import json
import os
import shutil
import tracemalloc
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import cast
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
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import (
    FFT_SIZE,
    MIC_RATE,
    PCEN_FULL_SCALE,
    PCEN_MAX_VALUE,
    Melbank,
    Melbanks,
)
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source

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
    biquad = aubio.digital_filter(3)
    biquad.set_biquad(*coeffs)
    return biquad


def _spectrum(norm: np.ndarray) -> aubio.cvec:
    frame = aubio.cvec(FFT_SIZE)
    frame.norm[:] = norm.astype(np.float32)
    return frame


def _pcen(melbank: Melbank) -> aubio.pcen:
    assert melbank._pcen is not None
    return melbank._pcen


def _frames(x: np.ndarray) -> Iterator[aubio.cvec]:
    """LedFx's analysis chain up to the melbanks: matt_mel pre-emphasis, pvoc."""
    pre_emphasis = _biquad((0.8268, -1.6536, 0.8268, -1.6536, 0.6536))
    pvoc = aubio.pvoc(FFT_SIZE, HOP)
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
    ledfx, _ = _melbanks()
    ledfx.hosts = list[str]()
    source = MagicMock(spec=AudioAnalysisSource)
    source._ledfx = ledfx
    source._config = AudioConfig()
    source.change_melbanks.side_effect = partial(
        AudioAnalysisSource.change_melbanks, source
    )
    give_audio_source(ledfx, source)
    request = MagicMock(spec=web.Request, method="PUT")
    request.json = AsyncMock(
        return_value={"melbanks": {"normalization": "pcen", "pcen_time_constant": 0.8}}
    )

    response = await ConfigEndpoint(ledfx).put(request)

    assert json.loads(response.text or "")["status"] == "success"
    assert ledfx.config.melbanks.normalization == "pcen"
    rebuilt = source._chosen_melbanks  # in use from the next audio block
    assert rebuilt.melbanks_config.pcen_time_constant == 0.8
    assert {p.normalization for p in rebuilt.melbank_processors} == {"pcen"}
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
        level = gain.update(np.max(fast_blur_array(expected, sigma=1.0)))
        if level > 0:
            expected /= level
        expected[:] = smoothing.update(expected)
        expected_filtered[:] = diff.update(expected - common.update(expected))

        melbank(frame, out, filtered)

        np.testing.assert_array_equal(out, expected)
        np.testing.assert_array_equal(filtered, expected_filtered)


# --- with aubio.pcen ---------------------------------------------------------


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


@pytest.mark.parametrize(("coeffs_type", "samples"), [("slaney", 40), ("fixed", 8)])
def test_pcen_matches_the_band_count(coeffs_type: str, samples: int):
    melbank = _melbank(coeffs_type=coeffs_type, normalization="pcen")

    assert _pcen(melbank).n_channels == samples
    _run(melbank, _drop_signal(1.0)[0])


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


class _ScriptedPcen:
    """Stands in for aubio.pcen: returns the values it is given, as aubio
    returns its own reused output vector."""

    def __init__(self, values: np.ndarray) -> None:
        self.values = values.astype(np.float32)

    def __call__(self, energies: np.ndarray, /) -> np.ndarray:
        return self.values


@pytest.mark.parametrize("peak_isolation", [0.0, 0.4, 0.99])
def test_pcen_output_is_scaled_capped_and_powered(peak_isolation: float):
    """LedFx's own stage after aubio.pcen: divided by PCEN_FULL_SCALE, capped
    so the result never passes PCEN_MAX_VALUE, then raised to the
    peak_isolation power."""
    melbank = _melbank(normalization="pcen", peak_isolation=peak_isolation)
    power = melbank.power_factor
    raw = np.array([0.0, PCEN_FULL_SCALE, 4 * PCEN_FULL_SCALE, 1e9] + [1.0] * 20)
    out = np.zeros(24)

    pcen = cast(aubio.pcen, _ScriptedPcen(raw))
    melbank._normalize_pcen(pcen, np.zeros(24, np.float32), out)

    expected = np.minimum(raw / PCEN_FULL_SCALE, PCEN_MAX_VALUE ** (1 / power)) ** power
    np.testing.assert_allclose(out, expected, rtol=1e-5)
    assert out[0] == 0 and out[1] == pytest.approx(1.0)
    assert out.max() == pytest.approx(PCEN_MAX_VALUE, rel=1e-5)


@pytest.mark.parametrize("blocks", [1, 3])
def test_pcen_mode_takes_the_larger_of_pcen_and_gain_per_band(blocks: int):
    """normalization="pcen": each band reads the larger of LedFx's PCEN stage
    and what the gain path gives it (#2250), then the usual filters. After
    skipped blocks, the gain and the filters move on by that many."""
    melbank = _melbank(normalization="pcen")
    scripted = _ScriptedPcen(np.zeros(24))
    melbank._pcen = cast(aubio.pcen, scripted)
    power = melbank.power_factor
    gain = ExpFilter(alpha_decay=0.01, alpha_rise=0.99)
    smoothing = ExpFilter(alpha_decay=0.7, alpha_rise=0.99)
    common = ExpFilter(alpha_decay=0.99, alpha_rise=0.01)
    diff = ExpFilter(alpha_decay=0.15, alpha_rise=0.99)
    rng = np.random.default_rng(3)
    out, filtered = np.zeros(24), np.zeros(24)
    expected, expected_filtered = np.zeros(24), np.zeros(24)
    pcen_wins = gain_wins = 0
    for _ in range(50):
        frame = _spectrum(rng.random(FFT_SIZE // 2 + 1))
        scripted.values = (2 * PCEN_FULL_SCALE * rng.random(24)).astype(np.float32)
        # The gain path: test_gain_path_is_unchanged's lines.
        gain_path = np.array(melbank.filterbank(frame), dtype=np.float64) ** power
        level = gain.update(np.max(fast_blur_array(gain_path, sigma=1.0)), blocks)
        if level > 0:
            gain_path /= level
        # The PCEN stage: test_pcen_output_is_scaled_capped_and_powered's.
        pcen_stage = (
            np.minimum(scripted.values / PCEN_FULL_SCALE, PCEN_MAX_VALUE ** (1 / power))
            ** power
        )
        pcen_wins += int(np.sum(pcen_stage > gain_path))
        gain_wins += int(np.sum(gain_path > pcen_stage))
        np.maximum(pcen_stage, gain_path, out=expected)
        expected[:] = smoothing.update(expected, blocks)
        expected_filtered[:] = diff.update(
            expected - common.update(expected, blocks), blocks
        )

        melbank(frame, out, filtered, blocks)

        # LedFx scales PCEN's output in float32.
        np.testing.assert_allclose(out, expected, rtol=1e-5)
        np.testing.assert_allclose(filtered, expected_filtered, rtol=1e-5, atol=1e-6)
    # Both paths decided some bands, so the test saw the maximum taken.
    assert pcen_wins > 100 and gain_wins > 100


def test_pcen_mode_reads_zero_from_silence():
    """From a silent start the gain path's gain is 0: every band reads 0 (the
    PCEN of silence), not the NaN a division by that gain would give."""
    melbank = _melbank(normalization="pcen")
    out, filtered = np.zeros(24), np.zeros(24)

    for _ in range(20):
        melbank(_spectrum(np.zeros(FFT_SIZE // 2 + 1)), out, filtered)

    assert melbank.mel_gain.value == 0
    np.testing.assert_array_equal(out, np.zeros(24))
    np.testing.assert_array_equal(filtered, np.zeros(24))


def test_pcen_mode_stays_finite_at_the_highest_peak_isolation():
    """A loud tone's band energy to the power of peak_isolation 0.99 is past
    the largest float: the bands stay finite, during it and after."""
    melbank = _melbank(
        normalization="pcen", peak_isolation=0.99, coeffs_type="mel", max_frequency=350
    )
    out, filtered = np.zeros(24), np.zeros(24)
    loud = _spectrum(np.full(FFT_SIZE // 2 + 1, 1000.0))
    with np.errstate(over="ignore"):
        assert np.max(melbank.filterbank(loud)) ** melbank.power_factor == np.inf

    for level in (1000.0, 1.0):
        for _ in range(5):
            melbank(_spectrum(np.full(FFT_SIZE // 2 + 1, level)), out, filtered)
            assert np.all(np.isfinite(out)) and np.all(np.isfinite(filtered))


def _unsmoothed(value: np.ndarray, times: int = 1) -> np.ndarray:
    return value


def test_pcen_mode_is_the_larger_of_gain_mode_and_pcen_alone():
    """On the drop signal, through the real aubio.pcen: before smoothing, each
    band reads exactly the larger of what gain mode and PCEN alone give it,
    and so is never negative or NaN."""
    pcen_mode = _melbank(normalization="pcen")
    gain_mode = _melbank()
    pcen_only = _melbank(normalization="pcen")
    for melbank in (pcen_mode, gain_mode):
        # Without smoothing, out is the normalised bands themselves.
        melbank.mel_smoothing = cast(ExpFilter, SimpleNamespace(update=_unsmoothed))
    n = 24
    outs = [np.zeros(n) for _ in range(3)]
    scratch = np.zeros(n)
    gain_wins = pcen_wins = 0
    for frame in _frames(_drop_signal(12.0)[0]):
        pcen_mode(frame, outs[0], scratch)
        gain_mode(frame, outs[1], scratch)
        pcen_only._normalize_pcen(
            _pcen(pcen_only), pcen_only.filterbank(frame), outs[2]
        )

        np.testing.assert_array_equal(outs[0], np.maximum(outs[1], outs[2]))
        assert np.all(outs[0] >= 0) and np.all(np.isfinite(outs[0]))
        gain_wins += int(np.sum(outs[1] > outs[2]))
        pcen_wins += int(np.sum(outs[2] > outs[1]))
    assert gain_wins > 0 and pcen_wins > 0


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


def _no_op(pcen: aubio.pcen, energies: np.ndarray, out: np.ndarray) -> None:
    """The measuring loop alone: on Python 3.11-3.13 its own ints show up as
    about 120 bytes of peak and 32 held, on 3.14 as nothing."""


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
