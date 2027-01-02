"""An input of this computer can be open and send nothing, not even silence, as when
PipeWire has no source for it. LedFx hears silence then, as from a microphone in a quiet
room, so the lights don't go on with the last sound."""

import copy
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.waterfall2d import Waterfall
from ledfx.silence_feed import AT_REST_AFTER, AT_REST_EVERY, SILENCE_AFTER
from tests.test_utilities.audio_core import MICROPHONE, a_core
from tests.test_utilities.fake_portaudio import FakePortAudio, FakeStream, portaudio
from tests.test_utilities.matrix import MatrixVirtual, frame_after

__all__ = ["portaudio"]  # a fixture

ROWS, COLUMNS = 8, 16
FRAME = 1 / 60


@pytest.fixture(autouse=True)
def own_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    """It is one for all sources."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )


class Light:
    """A matrix with Waterfall, black where it is silent, and the input it listens to."""

    def __init__(self, portaudio: FakePortAudio, audio: AudioConfig) -> None:
        self.core = a_core(always_on=False, audio=audio)
        self.effect = Waterfall(
            self.core,
            {"gradient": "linear-gradient(90deg, #000000 0%, #ffffff 100%)"},
        )
        self.effect.activate(MatrixVirtual(ROWS, COLUMNS))
        self.core.loop.run_ready()
        [self.stream] = portaudio.streams

    @property
    def source(self) -> AudioAnalysisSource:
        source = self.core.audio_service.source
        assert isinstance(source, AudioAnalysisSource)
        return source

    def show(self, seconds: float, sound: bool) -> np.ndarray:
        """The picture after this long with sound, or with nothing from the input."""
        for _ in range(round(seconds / FRAME)):
            if sound:
                send_tone(self.stream)
            self.core.loop.advance(FRAME)
            frame_after(self.effect, FRAME)
        return frame_after(self.effect, 0)


def send_tone(stream: FakeStream) -> None:
    assert stream.callback is not None
    tone = 0.8 * np.sin(np.arange(800) * 2 * np.pi * 300 / 48000, dtype=np.float32)
    stream.callback(tone, len(tone), None, None)


@pytest.fixture(params=["left alone", "opened again"])
def light(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Light:
    """Its input is left alone while it is quiet, or opened again now and then, as
    LedFx does where that means a fault."""

    def is_opened_again(hostapi: str, device: str) -> bool:
        return request.param == "opened again"

    monkeypatch.setattr(audio_module, "is_stalled_when_quiet", is_opened_again)
    return Light(portaudio, MICROPHONE)


def test_waterfall_runs_empty_when_the_input_sends_nothing(light: Light) -> None:
    assert light.show(4, sound=True).any()

    after_a_second = light.show(1, sound=False)

    assert not after_a_second[0].any()  # no new sound comes in
    assert after_a_second[-1].any()  # what was heard falls on
    assert not light.show(3, sound=False).any()
    assert light.show(0.1, sound=True)[0].any()


def test_the_volume_falls_so_that_the_action_for_silence_starts(light: Light) -> None:
    observer = MagicMock()
    light.core.audio_service.attach_silence_observer(observer)
    quiet = light.core.config.audio.min_volume
    light.show(1, sound=True)
    assert observer.report_volume.call_args.args[0] > quiet

    light.show(1, sound=False)

    assert observer.report_volume.call_args.args[0] <= quiet


def test_a_short_break_is_no_silence(light: Light) -> None:
    light.show(1, sound=True)
    heard = light.source.block_number

    light.show(SILENCE_AFTER - 0.05, sound=False)

    assert light.source.block_number == heard


def test_silence_ends_with_the_first_sound(light: Light) -> None:
    light.show(1, sound=True)
    light.show(1, sound=False)
    heard = light.source.block_number

    light.show(1, sound=True)

    assert light.source.block_number == heard + 60


def test_delayed_sound_is_heard_to_its_end(portaudio: FakePortAudio) -> None:
    delayed = MICROPHONE.model_copy(update={"delay_ms": 500})
    light = Light(portaudio, delayed)
    light.show(2, sound=True)
    light.show(0.5, sound=False)
    assert light.source.is_loud()

    light.show(0.5, sound=False)

    assert not light.source.is_loud()


def test_a_closed_input_gives_no_silence(light: Light) -> None:
    light.show(1, sound=False)
    light.source.deactivate()
    heard = light.source.block_number

    light.core.loop.advance(1)

    assert light.source.block_number == heard


def test_a_computer_that_is_quiet_all_day_has_little_to_do(light: Light) -> None:
    light.show(1, sound=True)
    light.core.loop.advance(AT_REST_AFTER + 1)
    heard = light.source.block_number

    light.core.loop.advance(60)

    blocks = light.source.block_number - heard
    at_rest = 60 / AT_REST_EVERY
    assert 0.9 * at_rest <= blocks <= at_rest + 1  # fewer while it is opened again
    assert light.show(0.1, sound=True)[0].any()


def test_silence_does_not_wait_for_a_block_that_hangs(light: Light) -> None:
    """LedFx's loop would stand still with it."""
    light.show(1, sound=True)
    heard = light.source.block_number

    with light.source.block_lock:
        light.core.loop.advance(1)

    assert light.source.block_number == heard
