import logging

# import time
from collections import namedtuple
from collections.abc import Sequence
from math import log

import aubio
import numpy as np

# import sounddevice as sd
from ledfx.configuration.models import (
    AudioInputConfig,
    MelbankCollectionEntry,
    MelbankConfig,
    MelbankNormalization,
    MelbanksConfig,
    replace_model,
)
from ledfx.effects import fast_blur_array, mel
from ledfx.effects.demand import Demand
from ledfx.effects.math import ExpFilter
from ledfx.events import Event, GraphUpdateEvent

# Since fft size and mic rate are tightly linked to melbank resolution,
# they're defined here and imported into ledfx.audio
# good to have it all in one place (and avoids circular imports)
# I've forced fft to use mic rate of 30000Hz even if mic is actually ~40000Hz.
# This increases frequency resolution a lot and reduces latency a bit,
# improved resolution is noticable for bass, where frequency differs by only 10s of Hz

# these parameters are hard coded and will break configs if changed

FFT_SIZE = 4096
MIC_RATE = 30000
MAX_FREQ = MIC_RATE // 2
MIN_FREQ = 20
MEL_MAX_FREQS = [350, 2000, MAX_FREQ]

FrequencyRange = namedtuple("FrequencyRange", "min,max")

FREQUENCY_RANGES = {
    "Ultra Low (1-20Hz)": FrequencyRange(1, 20),
    "Sub Bass (20-60Hz)": FrequencyRange(20, 60),
    "Bass (60-250Hz)": FrequencyRange(60, 250),
    "Low Midrange (250-500Hz)": FrequencyRange(250, 500),
    "Midrange (500Hz-2kHz)": FrequencyRange(500, 2000),
    "Upper Midrange (2Khz-4kHz)": FrequencyRange(2000, 4000),
    "High Midrange (4kHz-6kHz)": FrequencyRange(4000, 6000),
    "High Frequency (6kHz-24kHz)": FrequencyRange(6000, 24000),
}

LOWS_RANGE = f"Low ({MIN_FREQ}Hz-{MEL_MAX_FREQS[0]}Hz)"
MIDS_RANGE = f"Mid ({MEL_MAX_FREQS[0]}Hz-{MEL_MAX_FREQS[1]}Hz)"
HIGH_RANGE = f"High ({MEL_MAX_FREQS[1]}Hz-{MEL_MAX_FREQS[2]}Hz)"

FREQUENCY_RANGES_SIMPLE = {
    LOWS_RANGE: FrequencyRange(MIN_FREQ, MEL_MAX_FREQS[0]),
    MIDS_RANGE: FrequencyRange(MEL_MAX_FREQS[0], MEL_MAX_FREQS[1]),
    HIGH_RANGE: FrequencyRange(MEL_MAX_FREQS[1], MEL_MAX_FREQS[2]),
}

# normalization="pcen". aubio.pcen keeps librosa's defaults
# (gain 0.98, bias 2, power 0.5), which assume int32-scaled audio; LedFx's
# samples are in [-1, 1], so the band energies are scaled up first.
PCEN_INPUT_SCALE = 2.0**31
# PCEN output that maps to 1 before the peak_isolation power: about its 99th
# percentile on music, which gives the same spread of values as the gain path
# (median 99th percentile 0.83 vs 0.89 over five clips).
PCEN_FULL_SCALE = 1.75
# The gain path tops out near 2.5 (a lone band over its sigma-1 blurred peak).
# PCEN overshoots for about half a second when the music gets much louder;
# capping it there keeps effects and the downstream filters in today's range.
PCEN_MAX_VALUE = 2.5
# 0-d arrays: a Python or numpy scalar operand makes numpy allocate per call.
_PCEN_INPUT_SCALE = np.array(PCEN_INPUT_SCALE, dtype=np.float32)
_PCEN_OUTPUT_SCALE = np.array(1.0 / PCEN_FULL_SCALE, dtype=np.float32)

_LOGGER = logging.getLogger(__name__)


def fill_empty_bands(coeffs: np.ndarray) -> np.ndarray:
    """Fill each all-zero filterbank row from its nearest non-empty rows.

    A band narrower than the FFT bin spacing can hold no bin (aubio-ledfx
    0.5.0 leaves such a triangle all zeros, as librosa does), so it would
    stay dark whatever the music. Each empty row becomes the linear
    interpolation, by band index, of the nearest non-empty rows below and
    above it, or a copy of the only one there is. Since the filterbank is
    linear, the band then reads between its neighbours, as an effect
    interpolating the melbank to more pixels would.

    Changes coeffs (bands x bins) in place and returns the filled row indexes.
    """
    live = np.max(coeffs, axis=-1) > 0
    empty = np.flatnonzero(~live)
    rows = np.flatnonzero(live)
    if not len(empty) or not len(rows):
        return empty[:0]
    for row in empty:
        above = np.searchsorted(rows, row)
        if above == 0:
            coeffs[row] = coeffs[rows[0]]
        elif above == len(rows):
            coeffs[row] = coeffs[rows[-1]]
        else:
            low, high = rows[above - 1], rows[above]
            t = (row - low) / (high - low)
            coeffs[row] = (1 - t) * coeffs[low] + t * coeffs[high]
    return empty


def _hop_size(audio: object) -> int:
    """Samples per audio frame: the PCEN smoother runs once per frame."""
    sample_rate: int = getattr(
        getattr(audio, "_config", None),
        "sample_rate",
        AudioInputConfig.model_fields["sample_rate"].default,
    )
    return MIC_RATE // sample_rate


class MelbankProcessorConfig(MelbankConfig):
    """One melbank's config with the global melbanks settings applied.

    Runtime only: never persisted or served, so it adds no schema. The global
    settings arrive already checked by MelbanksConfig. Frozen (inherited):
    changes go through replace_model.
    """

    samples: int
    peak_isolation: float
    coeffs_type: str
    normalization: MelbankNormalization = "gain"
    pcen_time_constant: float = 0.4


class Melbank:
    """A single melbank"""

    def __init__(self, audio, config):
        """Initialize all the melbank related variables"""
        self._audio = audio
        self._config = MelbankProcessorConfig.model_validate(config)
        # adjustable power (peak isolation) based on parameter a (0-1)
        # a=0    -> linear response (filter bank value maps to itself)
        # a=0.4  -> roughly equivalent to filter_banks ** 2.0
        # a=0.6  -> roughly equivalent to filter_banks ** 3.0
        # a=1    -> no response (infinite power as filter bank value approaches 1)
        # https://www.desmos.com/calculator/xxa2l9radu
        self.power_factor = np.tan(0.5 * np.pi * (self._config.peak_isolation + 1) / 2)

        # Few difference coefficient types for experimentation
        if self._config.coeffs_type == "triangle":
            melbank_mel = np.linspace(
                aubio.hztomel(self._config.min_frequency),
                aubio.hztomel(self._config.max_frequency),
                self._config.samples + 2,
            )
            self.melbank_frequencies = np.array(
                [aubio.meltohz(mel) for mel in melbank_mel]
            ).astype(np.float32)
            # To mel and back, MAX_FREQ comes out as 15000.02: aubio warns of an
            # edge above half the sample rate.
            np.minimum(self.melbank_frequencies, MAX_FREQ, out=self.melbank_frequencies)

            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_triangle_bands(self.melbank_frequencies, MIC_RATE)
            self.melbank_frequencies = self.melbank_frequencies[1:-1]

        elif self._config.coeffs_type == "bark":
            melbank_bark = np.linspace(
                6.0 * np.arcsinh(self._config.min_frequency / 600.0),
                6.0 * np.arcsinh(self._config.max_frequency / 600.0),
                self._config.samples + 2,
            )
            self.melbank_frequencies = (600.0 * np.sinh(melbank_bark / 6.0)).astype(
                np.float32
            )

            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_triangle_bands(self.melbank_frequencies, MIC_RATE)
            self.melbank_frequencies = self.melbank_frequencies[1:-1]

        # Slaney coefficients will always produce 40 samples spanning 133Hz to
        # 6000Hz
        elif self._config.coeffs_type == "slaney":
            self.filterbank = aubio.filterbank(40, FFT_SIZE)
            self.filterbank.set_mel_coeffs_slaney(MIC_RATE)

            # Sanley frequencies are linear-log spaced where 133Hz to 1000Hz is linear
            # spaced and 1000Hz to 6000Hz is log spaced. It also produced a hardcoded
            # 40 samples.
            lowestFrequency = 133.3
            linearSpacing = 66.6666666
            logSpacing = 1.0711703
            linearFilters = 13
            logFilters = 27
            linearSpacedFreqs = (
                lowestFrequency + np.arange(0, linearFilters) * linearSpacing
            )
            logSpacedFreqs = linearSpacedFreqs[-1] * np.power(
                logSpacing, np.arange(1, logFilters + 1)
            )

            self._config = replace_model(self._config, samples=40)
            self.melbank_frequencies = np.hstack(
                (linearSpacedFreqs, logSpacedFreqs)
            ).astype(np.float32)

        # Standard mel coefficients
        elif self._config.coeffs_type == "mel":
            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_mel_coeffs(
                MIC_RATE,
                self._config.min_frequency,
                self._config.max_frequency,
            )
            # The labels are the band centres aubio uses: samples + 2 edges
            # spaced evenly on Slaney's mel scale, band i peaking at edge i + 1.
            melbank_mel = np.linspace(
                aubio.hztomel(self._config.min_frequency),
                aubio.hztomel(self._config.max_frequency),
                self._config.samples + 2,
            )
            self.melbank_frequencies = np.array(
                [aubio.meltohz(mel) for mel in melbank_mel[1:-1]]
            ).astype(np.float32)

        # HTK mel coefficients
        elif self._config.coeffs_type == "htk":
            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_mel_coeffs_htk(
                MIC_RATE,
                self._config.min_frequency,
                self._config.max_frequency,
            )
            # The labels are the band centres aubio uses: samples + 2 edges
            # spaced evenly on the HTK mel scale, band i peaking at edge i + 1.
            melbank_mel = np.linspace(
                aubio.hztomel(self._config.min_frequency, htk=True),
                aubio.hztomel(self._config.max_frequency, htk=True),
                self._config.samples + 2,
            )
            self.melbank_frequencies = np.array(
                [aubio.meltohz(mel, htk=True) for mel in melbank_mel[1:-1]]
            ).astype(np.float32)

        # Coefficients based on Scott's audio reactive led project
        elif self._config.coeffs_type == "scott":
            (
                melmat,
                center_frequencies_hz,
                _freqs,
            ) = mel.compute_melmat(
                num_mel_bands=self._config.samples,
                freq_min=self._config.min_frequency,
                freq_max=self._config.max_frequency,
                num_fft_bands=int(FFT_SIZE // 2) + 1,
                sample_rate=MIC_RATE,
            )
            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_coeffs(melmat.astype(np.float32))
            self.melbank_frequencies = center_frequencies_hz

        # "Mel"-spacing based on Scott's audio reactive led project. This
        # should in theory be the same as the above, but there seems to be
        # slight differences. Leaving both for science!
        elif self._config.coeffs_type == "scott_mel":

            def hertz_to_scott(freq):
                return 3340.0 * log(1 + (freq / 250.0), 9)

            def scott_to_hertz(scott):
                return 250.0 * (9 ** (scott / 3340.0)) - 250.0

            melbank_scott = np.linspace(
                hertz_to_scott(self._config.min_frequency),
                hertz_to_scott(self._config.max_frequency),
                self._config.samples + 2,
            )
            self.melbank_frequencies = np.array(
                [scott_to_hertz(scott) for scott in melbank_scott]
            ).astype(np.float32)

            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_triangle_bands(self.melbank_frequencies, MIC_RATE)
            self.melbank_frequencies = self.melbank_frequencies[1:-1]

        # Modified scott_mel, spreads out the low range and compresses the
        # highs
        elif self._config.coeffs_type == "matt_mel":

            def hertz_to_matt(freq):
                return 3700.0 * log(1 + (freq / 230.0), 12)

            def matt_to_hertz(matt):
                return 230.0 * (12 ** (matt / 3700.0)) - 230.0

            melbank_matt = np.linspace(
                hertz_to_matt(self._config.min_frequency),
                hertz_to_matt(self._config.max_frequency),
                self._config.samples + 2,
            )
            self.melbank_frequencies = np.array(
                [matt_to_hertz(matt) for matt in melbank_matt]
            ).astype(np.float32)

            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_triangle_bands(self.melbank_frequencies, MIC_RATE)
            self.melbank_frequencies = self.melbank_frequencies[1:-1]

        elif self._config.coeffs_type == "fixed":
            ranges = FREQUENCY_RANGES.values()
            upper_edges_hz = np.zeros(len(ranges))
            lower_edges_hz = np.zeros(len(ranges))
            for idx, value in enumerate(ranges):
                lower_edges_hz[idx] = value.min
                upper_edges_hz[idx] = value.max

            (
                melmat,
                center_frequencies_hz,
                _freqs,
            ) = mel.compute_melmat_from_range(
                lower_edges_hz=lower_edges_hz,
                upper_edges_hz=upper_edges_hz,
                num_fft_bands=int(FFT_SIZE // 2) + 1,
                sample_rate=MIC_RATE,
            )

            self._config = replace_model(
                self._config, samples=len(center_frequencies_hz)
            )
            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_coeffs(melmat.astype(np.float32))
            self.melbank_frequencies = center_frequencies_hz

        elif self._config.coeffs_type == "fixed_simple":
            ranges = FREQUENCY_RANGES_SIMPLE.values()
            upper_edges_hz = np.zeros(len(ranges))
            lower_edges_hz = np.zeros(len(ranges))
            for idx, value in enumerate(ranges):
                lower_edges_hz[idx] = value.min
                upper_edges_hz[idx] = value.max

            (
                melmat,
                center_frequencies_hz,
                _freqs,
            ) = mel.compute_melmat_from_range(
                lower_edges_hz=lower_edges_hz,
                upper_edges_hz=upper_edges_hz,
                num_fft_bands=int(FFT_SIZE // 2) + 1,
                sample_rate=MIC_RATE,
            )

            self._config = replace_model(
                self._config, samples=len(center_frequencies_hz)
            )
            self.filterbank = aubio.filterbank(self._config.samples, FFT_SIZE)
            self.filterbank.set_coeffs(melmat.astype(np.float32))
            self.melbank_frequencies = center_frequencies_hz

        else:
            raise ValueError(f"Unknown coeffs_type {self._config.coeffs_type}")

        self.melbank_frequencies = self.melbank_frequencies.astype(int)

        coeffs = self.filterbank.get_coeffs()
        peaks = np.max(coeffs, axis=-1)
        changed = False
        # Normalize the filterbank triangles to a consistent height, the
        # default coeffs (for types other than these three) will be normalized
        # by the triangles area which results in an uneven melbank.
        # An empty band has a peak of 0 and is left alone, not divided into NaN.
        if self._config.coeffs_type not in (
            "scott",
            "scott_mel",
            "matt_mel",
        ):
            np.divide(coeffs, peaks[:, None], out=coeffs, where=peaks[:, None] > 0)
            changed = True
        filled = fill_empty_bands(coeffs)
        if len(filled):
            _LOGGER.debug(
                "Melbank %s-%sHz, %s %s bands: bands %s hold no FFT bin; "
                "each follows its neighbours.",
                self._config.min_frequency,
                self._config.max_frequency,
                self._config.samples,
                self._config.coeffs_type,
                filled.tolist(),
            )
            changed = True
        if changed:
            self.filterbank.set_coeffs(coeffs)

        # Build up some of the common filters
        self.mel_gain = ExpFilter(alpha_decay=0.01, alpha_rise=0.99)
        self.mel_smoothing = ExpFilter(alpha_decay=0.7, alpha_rise=0.99)
        self.common_filter = ExpFilter(alpha_decay=0.99, alpha_rise=0.01)
        self.diff_filter = ExpFilter(alpha_decay=0.15, alpha_rise=0.99)

        # The gain path raises energies to power_factor (127 at peak_isolation
        # 0.99), which overflows for a band louder than this. They are measured
        # in a unit that keeps them below it: 1 until one is louder.
        self._energy_limit: float = 1e300 ** (1.0 / self.power_factor)
        self._energy_unit = 1.0

        self._pcen: aubio.pcen | None = None
        self.normalization: str = self._config.normalization
        if self.normalization == "pcen":
            self._setup_pcen(audio)

    def _raise_energy_unit(self, unit: float) -> None:
        """Measure the energies in this larger unit, and the gain with them, so
        the bands read what they would if the power had not overflowed."""
        if self.mel_gain.value is not None:
            self.mel_gain.value *= (self._energy_unit / unit) ** self.power_factor
        self._energy_unit = unit

    def _apply_gain(self, bands: np.ndarray, blocks: int) -> None:
        """The gain path, in place: band energies to the peak_isolation power,
        divided by the gain, which moves on by blocks."""
        loudest = float(np.max(bands))
        if loudest > self._energy_limit * self._energy_unit:
            self._raise_energy_unit(2.0 * loudest / self._energy_limit)
        bands /= self._energy_unit
        np.power(bands, self.power_factor, out=bands)
        gain = self.mel_gain.update(np.max(fast_blur_array(bands, sigma=1.0)), blocks)
        # The gain is 0 only when every band is 0 (silence from the first
        # frame, or for long enough that its decay underflows): leave them
        # at 0 instead of dividing into NaN, which the smoothing filters
        # would then keep for good.
        if gain > 0:
            bands /= gain

    def _setup_pcen(self, audio: object) -> None:
        """Build this melbank's PCEN."""
        self._pcen = aubio.pcen(self._config.samples, _hop_size(audio), MIC_RATE)
        self._pcen.set_time_constant(self._config.pcen_time_constant)
        self._pcen_buffer = np.zeros(self._config.samples, dtype=np.float32)
        self._pcen_power = np.array(self.power_factor, dtype=np.float64)
        # Capping before the power keeps it finite at any peak_isolation, and
        # caps the result at PCEN_MAX_VALUE.
        self._pcen_cap = np.array(
            PCEN_MAX_VALUE ** (1.0 / self.power_factor), dtype=np.float64
        )
        self._gain_path_buffer = np.zeros(self._config.samples, dtype=np.float64)

    def _normalize_pcen(
        self, pcen: aubio.pcen, energies: np.ndarray, filter_banks: np.ndarray
    ) -> None:
        """PCEN, then the peak_isolation power, written into filter_banks.

        Every step writes into a buffer made in _setup_pcen and aubio reuses
        its output vector, so a frame allocates nothing here.
        """
        np.multiply(energies, _PCEN_INPUT_SCALE, out=self._pcen_buffer)
        np.multiply(pcen(self._pcen_buffer), _PCEN_OUTPUT_SCALE, out=self._pcen_buffer)
        np.copyto(filter_banks, self._pcen_buffer)
        np.minimum(filter_banks, self._pcen_cap, out=filter_banks)
        np.power(filter_banks, self._pcen_power, out=filter_banks)

    def __call__(
        self,
        frequency_domain: aubio.cvec,
        filter_banks: np.ndarray,
        filter_banks_filtered: np.ndarray,
        blocks: int = 1,
    ) -> None:
        """
        computes the melbank curve for frequency domain .
        this function has been modified a bit to make sure all operations
        are applied to filter_banks in place

        blocks: how many audio blocks have passed since the last call. The
        gain and the smoothing move on by that many; PCEN by one.
        """

        # Compute the filterbank from the frequency information.
        energies = self.filterbank(frequency_domain)

        pcen = self._pcen
        if pcen is not None:
            # PCEN: each band is normalised by its own recent level.
            self._normalize_pcen(pcen, energies, filter_banks)
            # PCEN alone reads a loud band about as high as a quiet one, so
            # loud bands lose their height and the lows lose the pulse the
            # volume beat reads (#2250). Each band takes the larger of PCEN
            # and the gain path below: loud bands read as they do with gain,
            # quiet bands and quiet passages keep PCEN's level.
            self._gain_path_buffer[:] = energies
            self._apply_gain(self._gain_path_buffer, blocks)
            np.maximum(filter_banks, self._gain_path_buffer, out=filter_banks)
        else:
            filter_banks[:] = energies
            self._apply_gain(filter_banks, blocks)

        filter_banks[:] = self.mel_smoothing.update(filter_banks, blocks)

        self.common_filter.update(filter_banks, blocks)
        filter_banks_filtered[:] = self.diff_filter.update(
            filter_banks - self.common_filter.value, blocks
        )


def _default_id(index: int) -> str:
    """The id of a melbank that LedFx builds from max_frequencies."""
    return f"melbank-{index}"


def _default_name(index: int) -> str:
    """The name of a melbank that LedFx builds from max_frequencies."""
    return f"Melbank {index}"


def built_by_ledfx(collection: Sequence[MelbankCollectionEntry]) -> bool:
    """Whether LedFx filled in this collection from max_frequencies, so that
    it can be built again. max_frequency isn't compared: the setting can have
    changed since, from when a change did nothing."""
    lowest = MelbankConfig().min_frequency
    return bool(collection) and all(
        entry.id == _default_id(index)
        and entry.config.name == _default_name(index)
        and entry.config.min_frequency == lowest
        for index, entry in enumerate(collection)
    )


class Melbanks:
    """
    Creates a set of filterbanks to process FFT at different resolutions.
    A constant amount are used to ensure consistent performance.
    If each virtual had its own melbank, you could run into performance issues
    with a high number of virtuals.
    """

    DEFAULT_MELBANK_CONFIG = MelbankConfig().model_dump()

    def __init__(self, ledfx, audio, config):
        self._ledfx = ledfx
        self._audio = audio
        self.update_config(config)
        self.dev_enabled = self._ledfx.dev_enabled()

    def update_config(self, config):
        self.melbanks_config = MelbanksConfig.model_validate(config)
        # Global settings every melbank is built with; not editable per melbank,
        # so they are stripped from the melbank_collection config below.
        global_settings = self.melbanks_config.model_dump(
            include={
                "samples",
                "peak_isolation",
                "coeffs_type",
                "normalization",
                "pcen_time_constant",
            }
        )
        self.melbank_collection = [
            {"id": entry.id, "config": entry.config.model_dump()}
            for entry in self._ledfx.config.melbank_collection
        ]
        # set up the melbanks
        self.melbank_processors = []

        if not self.melbank_collection:
            for i, freq in enumerate(self.melbanks_config.max_frequencies):
                melbank_config = {
                    **self.DEFAULT_MELBANK_CONFIG,
                    "name": _default_name(i),
                    "max_frequency": freq,
                    **global_settings,
                }
                melbank = Melbank(self._audio, melbank_config)
                self.melbank_processors.append(melbank)
                self.melbank_collection.append(
                    {"id": _default_id(i), "config": melbank_config}
                )
                _LOGGER.debug("Melbank %s created from default config.", i)
        else:
            for melbank in self.melbank_collection:
                melbank_id = melbank["id"]
                # Load the individual melbank config
                melbank_config = melbank["config"]
                # Apply the global melbanks_config to the individual melbank_config
                melbank_config.update(global_settings)
                melbank = Melbank(self._audio, melbank_config)
                self.melbank_processors.append(melbank)
                _LOGGER.debug("Melbank %s loaded from config.", melbank_id)

        self.cleaned_melbank_collection = [
            {
                "id": melbank["id"],
                "config": {
                    k: v
                    for k, v in melbank["config"].items()
                    if k not in global_settings
                },
            }
            for melbank in self.melbank_collection
        ]

        self._ledfx.config.melbank_collection = [
            MelbankCollectionEntry.model_validate(entry)
            for entry in self.cleaned_melbank_collection
        ]
        # Shared, not copied: MelbanksConfig is frozen.
        self._ledfx.config.melbanks = self.melbanks_config
        # some useful info that will be accessed faster as variables
        self.mel_count = len(self.melbank_processors)
        # Where each melbank ends. melbanks_config.max_frequencies can say
        # something else, as a stored melbank_collection goes before it.
        self.max_frequencies = tuple(
            processor._config.max_frequency for processor in self.melbank_processors
        )
        self.mel_len = self.melbanks_config.samples
        # set up melbank data buffers.
        # these are stored as numpy arrays in a tuple to allow direct access to the buffers
        # Only a melbank that want() was called for is of the current block:
        # call it before every read. An unread one can be 3 blocks old.
        self.melbanks = tuple(np.zeros(self.mel_len) for _ in range(self.mel_count))
        self.melbanks_filtered = tuple(
            np.zeros(self.mel_len) for _ in range(self.mel_count)
        )
        # New melbanks have had no reader yet: each reader asks on every read.
        self._demand = [Demand() for _ in self.melbank_processors]
        # How many blocks ago each melbank was last computed.
        self._blocks_behind = [0 for _ in self.melbank_processors]
        # Whether this block is above minimum_volume.
        self._loud = False

    @property
    def minimum_volume(self) -> float:
        """The source's min_volume as it is now: below it the melbanks are
        zeroed. Read each frame, since a change to the audio config keeps
        the melbanks (it rebuilds them only for a melbanks change)."""
        return self._audio._config.min_volume

    # A melbank that nothing reads is computed for one block in this many.
    # Its gain then still follows the music: left alone, it would make the
    # next reader's lights dark for seconds if the music got quieter.
    UNREAD_INTERVAL = 4

    def want(self, index: int) -> None:
        """Say that this melbank is about to be read, and bring it up to this
        block. Call it before every read, on the audio thread."""
        self._demand[index].read()
        if self._loud and self._blocks_behind[index]:
            self._catch_up(index)

    def _catch_up(self, index: int) -> None:
        self.melbank_processors[index](
            self._audio._frequency_domain,
            self.melbanks[index],
            self.melbanks_filtered[index],
            self._blocks_behind[index],
        )
        self._blocks_behind[index] = 0

    def __call__(self):
        # fastest way i could think of.
        # melbank function is directly referenced by the self.melbanks tuple.
        # melbank function is given the data buffer to operate directly on
        # rather than returning and assigning the data.
        # Only do the melbank processing if the volume is above the threshold
        self._loud = self._audio.volume(filtered=True) > self.minimum_volume

        if self._loud:
            # Blocks below the threshold are not counted: they compute nothing.
            for index, demand in enumerate(self._demand):
                self._blocks_behind[index] += 1
                due = self._blocks_behind[index] >= self.UNREAD_INTERVAL
                if demand.next_block() or due:
                    self._catch_up(index)
        else:
            for melbank in self.melbanks:
                melbank[:] = 0
            for melbank_filtered in self.melbanks_filtered:
                melbank_filtered[:] = 0

        if self.dev_enabled:
            for i in range(len(self.melbank_processors)):
                self.send_melbank_event(i)
        else:
            self.send_melbank_event(len(self.melbank_processors) - 1)
        self.send_spectrum()

    def send_spectrum(self) -> None:
        """Give who watches the spectrum the melbank that reaches highest."""
        if not self._audio._audio_stream_active:
            return
        watchers = self._ledfx.spectrum.take_due()
        if watchers:
            highest = len(self.melbank_processors) - 1
            self.want(highest)
            self._ledfx.spectrum.send(
                watchers,
                self.melbanks_filtered[highest],
                self.melbank_processors[highest].melbank_frequencies,
            )

    def send_melbank_event(self, i):
        graph_id = f"melbank_{i}"
        events = self._ledfx.events
        # GraphUpdateEvent copies both arrays with tolist(); skip it when unseen.
        if not self._audio._audio_stream_active or not events.may_have_listeners(
            Event.GRAPH_UPDATE, {"graph_id": graph_id}
        ):
            return
        self.want(i)
        events.fire_event(
            GraphUpdateEvent(
                graph_id,
                self.melbanks_filtered[i],
                self.melbank_processors[i].melbank_frequencies,
            )
        )
