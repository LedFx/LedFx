"""While a browser sends no sound, LedFx hears silence, as a microphone in a quiet room
gives: the lights settle, and the action for silence starts."""

import asyncio
import time
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import samplerate

from ledfx.api import web_audio
from ledfx.api.web_audio import WebAudioStream
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.energy import EnergyAudioEffect
from ledfx.effects.melbank import FrequencyRange
from ledfx.silence_feed import SILENCE_AFTER
from tests.effect_builder.test_listen import audio
from tests.test_effects_at_any_frame_rate import draw, pixels_of
from tests.test_utilities.fake_ledfx import fake_ledfx

__all__ = ["audio"]  # a fixture

RATE = 48000
SIXTIETH = RATE // 60


@pytest.fixture(autouse=True)
def listed() -> Iterator[None]:
    with patch.dict(web_audio.WEB_AUDIO_CLIENTS, {"desk": RATE}, clear=True):
        yield


def tone(samples: int = SIXTIETH) -> np.ndarray:
    return 0.8 * np.sin(np.arange(samples) * 2 * np.pi * 200 / RATE, dtype=np.float32)


class Heard:
    """What LedFx is given, and when."""

    def __init__(self) -> None:
        self.blocks: list[tuple[float, np.ndarray]] = []
        self.stream = WebAudioStream("desk", self.hear, loop=asyncio.get_running_loop())
        self.stream.start()

    def hear(self, block: np.ndarray, *_: None) -> None:
        self.blocks.append((time.monotonic(), block))

    def silences(self) -> list[float]:
        """When each block of silence came."""
        return [at for at, block in self.blocks if not block.any()]


async def test_silence_follows_the_sound_until_it_is_back() -> None:
    heard = Heard()
    heard.stream.data = tone()
    ended = time.monotonic()
    await asyncio.sleep(SILENCE_AFTER + 0.5)
    silences = heard.silences()
    assert silences[0] - ended >= SILENCE_AFTER
    assert 20 <= len(silences) <= 33  # half a second of them
    assert {len(block) for _, block in heard.blocks} == {SIXTIETH}

    heard.stream.data = tone()
    before = len(heard.silences())
    await asyncio.sleep(0.1)
    assert len(heard.silences()) == before
    heard.stream.stop()


async def test_a_short_break_of_the_network_is_no_silence() -> None:
    heard = Heard()
    for _ in range(3):
        heard.stream.data = tone()
        await asyncio.sleep(0.15)
    assert heard.silences() == []
    heard.stream.stop()


async def test_a_browser_that_sends_long_blocks_has_no_silence_between_them() -> None:
    heard = Heard()
    for _ in range(3):
        heard.stream.data = tone(RATE * 4 // 10)
        await asyncio.sleep(0.4)
    assert heard.silences() == []
    heard.stream.stop()


async def test_a_stream_that_was_stopped_gives_no_silence() -> None:
    heard = Heard()
    heard.stream.stop()
    await asyncio.sleep(SILENCE_AFTER + 0.1)
    assert heard.blocks == []


async def test_the_lights_settle_and_the_volume_falls(
    audio: AudioAnalysisSource,
) -> None:
    """The action for silence goes by the volume."""
    audio.resampler = samplerate.Resampler("sinc_medium", channels=1)
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = EnergyAudioEffect(core, {})
    hearing = FrequencyRange(20, 10000)
    effect.activate(MagicMock(effective_pixel_count=60, frequency_range=hearing))
    effect.audio = audio
    audio.subscribe(effect._audio_data_updated)
    stream = WebAudioStream(
        "desk", audio._audio_sample_callback, loop=asyncio.get_running_loop()
    )
    stream.start()

    def brightest() -> float:
        draw(effect, frames=1, frame_rate=60)
        return float(pixels_of(effect).max())

    for _ in range(60):
        stream.data = tone()
        lit = brightest()
    assert lit > 100
    quiet = core.config.audio.min_volume
    assert audio.volume() > quiet

    async with asyncio.timeout(5):
        while brightest() > 1 or audio.volume() > quiet:
            await asyncio.sleep(1 / 60)
    stream.stop()
