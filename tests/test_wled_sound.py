"""What a WLED gets to know of the sound that LedFx hears."""

import copy
from collections.abc import Callable
from itertools import pairwise
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx import wled_sound
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.melbank import MIC_RATE
from ledfx.spectrum import Watcher
from ledfx.wled_sound import SILENCE, WledSound, is_wled_sound
from tests.test_utilities.audio_core import MICROPHONE, a_core
from tests.test_utilities.clock import HandClock
from tests.test_utilities.fake_portaudio import FakePortAudio, listen, portaudio
from tests.test_utilities.wled_receiver import Heard, decode

__all__ = ["portaudio"]  # a fixture

BLOCKS_PER_SECOND = 60
BLOCK = MIC_RATE // BLOCKS_PER_SECOND

# From the comments beside WLED's bands: which of them a frequency is in.
BAND_OF_HZ = {100: 1, 350: 4, 1000: 7, 2700: 11, 6000: 14}

Hear = Callable[[NDArray[np.floating]], list[Heard]]


@pytest.fixture
def hear(portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch) -> Hear:
    """LedFx hears a sound, and this returns what a WLED makes of the packets."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    clock = HandClock()
    monkeypatch.setattr(wled_sound, "clock", clock)
    core: MagicMock = a_core(always_on=False, audio=MICROPHONE)
    core.spectrum.take_due.return_value = list[Watcher]()  # nobody else wants a melbank
    listen(core)
    source = core.audio_service.source
    sound_for_wled = WledSound()

    def play(sound: NDArray[np.floating]) -> list[Heard]:
        heard: list[Heard] = []
        for start in range(0, len(sound) - BLOCK + 1, BLOCK):
            block = sound[start : start + BLOCK].astype(np.float32)
            source._audio_sample_callback(block, BLOCK, None, None)
            packet = sound_for_wled.next_packet(source)
            clock.now += 1 / BLOCKS_PER_SECOND
            if packet is not None:
                wled_hears = decode(packet)
                assert wled_hears is not None, "WLED ignores the packet"
                heard.append(wled_hears)
        return heard

    return play


def seconds(length: float) -> NDArray[np.floating]:
    return np.arange(round(length * MIC_RATE)) / MIC_RATE


def tone(hz: float, level: float = 0.5, length: float = 1.0) -> NDArray[np.floating]:
    return level * np.sin(2 * np.pi * hz * seconds(length))


def kicks(every: float, length: float) -> NDArray[np.floating]:
    since_kick = seconds(length) % every
    return 0.8 * np.sin(2 * np.pi * 55 * since_kick) * np.exp(-14 * since_kick)


@pytest.mark.parametrize("hz", BAND_OF_HZ)
def test_a_tone_is_loudest_in_wleds_band_for_it(hear: Hear, hz: int) -> None:
    last = hear(tone(hz))[-1]
    assert int(np.argmax(last.fft_result)) == BAND_OF_HZ[hz]
    assert last.fft_result[BAND_OF_HZ[hz]] > 150
    assert last.major_peak == pytest.approx(hz, abs=20)


def test_a_deep_bass_is_at_the_lowest_frequency_that_wled_draws(hear: Hear) -> None:
    assert 80 <= hear(tone(45))[-1].major_peak < 100


@pytest.mark.parametrize("level", [0.9, 0.05])
def test_the_volume_fills_wleds_range_at_any_level(hear: Hear, level: float) -> None:
    last = hear(tone(440, level))[-1]
    assert last.volume_raw == pytest.approx(255, abs=5)
    assert last.volume_smooth == pytest.approx(255, abs=5)
    assert last.magnitude == pytest.approx(16 * 255, rel=0.05)


def test_the_loudest_sound_is_not_black_in_gravimeter(hear: Hear) -> None:
    """At the sensitivity that it comes with, 128, in mode_gravcenter_base of WLED 16.0.1.
    It takes 256 for 0, as it keeps the amount of colour in one byte."""
    loudest = hear(tone(440))[-1].volume_smooth
    segment_sample_avg = loudest * 128 / 255 * 0.25
    amount_of_colour = int(segment_sample_avg * 8)
    assert 250 <= amount_of_colour <= 255


def test_the_volume_follows_the_music(hear: Hear) -> None:
    hear(tone(440, 0.5))
    quieter = hear(tone(440, 0.1, length=0.5))[-1]
    assert 30 < quieter.volume_smooth < 120


def test_silence_is_silence(hear: Hear) -> None:
    hear(tone(440))
    last = hear(np.zeros(MIC_RATE))[-1]
    assert (last.volume_raw, last.magnitude, last.fft_result) == (0, 0, [0] * 16)
    assert last.volume_smooth < 0.01
    assert not last.sample_peak

    told = decode(SILENCE)
    assert told is not None
    assert told.is_silence()


def test_every_packet_has_the_bands_of_its_own_block(hear: Hear) -> None:
    """The melbanks that nobody reads are only brought up to date now and then."""
    seconds = np.arange(2 * MIC_RATE) / MIC_RATE
    rising = 0.5 * np.sin(2 * np.pi * (300 + 700 * seconds) * seconds)
    bands = [heard.fft_result for heard in hear(rising)][10:]
    assert all(now != before for before, now in pairwise(bands))


def test_each_kick_is_told_once_also_from_a_block_without_a_packet(hear: Hear) -> None:
    # One in three blocks has no packet, and the kicks come at each of them in turn.
    every = 31 / BLOCKS_PER_SECOND
    hear(kicks(every, length=8 * every))
    heard = hear(kicks(every, length=12 * every))
    assert sum(each.sample_peak for each in heard) == 12


def test_wled_has_time_to_read_each_packet(hear: Hear) -> None:
    assert len(hear(tone(440, length=2))) == pytest.approx(80, abs=1)


def test_what_wled_takes_for_sound() -> None:
    assert is_wled_sound(SILENCE)
    assert is_wled_sound(b"00001\0" + bytes(82))  # before 0.14
    assert not is_wled_sound(b"00003\0" + bytes(38))
    assert not is_wled_sound(b"00002\0")  # WLED takes only a whole one
    assert not is_wled_sound(b"")
