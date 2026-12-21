"""Nothing the event loop asks of the audio stream makes it wait (#2185).

Opening and closing a stream can take seconds (a driver, a Sendspin
connection), and so can PortAudio's restart, which is the only way to make it
look at the devices again. The loop hands them to another thread.
"""

import asyncio
import threading
import time
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from ledfx.audio_service import AudioService
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioInputSource
from ledfx.events import AudioDeviceListChangedEvent, Event
from tests.test_audio_config_change_stream import (
    MICROPHONE,
    a_core,
    an_effect_callback,
)
from tests.test_audio_stream_changes import SlowOpens, opens

__all__ = ["opens"]  # a fixture


def a_core_on_this_loop(audio: AudioConfig = MICROPHONE) -> MagicMock:
    """A core whose loop is the one the test runs on."""
    core = a_core(always_on=False, audio=audio)
    core.loop = asyncio.get_running_loop()
    return core


async def eventually(happened: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not happened():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)


def choose_the_other_device(audio: AudioService) -> None:
    audio.select_device(1)


def change_a_setting(audio: AudioService) -> None:
    shared = AudioConfig.model_validate({**MICROPHONE.model_dump(), "delay_ms": 10})
    audio.apply_audio_config(shared)


def refresh_the_device_list(audio: AudioService) -> None:
    audio.handle_device_list_change()


@pytest.mark.parametrize(
    "change",
    [choose_the_other_device, change_a_setting, refresh_the_device_list],
)
async def test_a_change_to_an_open_stream_does_not_hold_up_the_loop(
    opens: SlowOpens, change: Callable[[AudioService], None]
) -> None:
    core = a_core_on_this_loop()
    core.audio_service.subscribe(an_effect_callback)
    await eventually(AudioInputSource.stream_active)
    opens.blocking = True

    change(core.audio_service)
    reopened_meanwhile = len(opens.devices) > 1
    opens.let_go.set()

    assert not reopened_meanwhile
    await eventually(lambda: len(opens.devices) == 2)
    await eventually(AudioInputSource.stream_active)


async def test_a_first_subscribe_does_not_hold_up_the_loop(opens: SlowOpens) -> None:
    core = a_core_on_this_loop()
    opens.blocking = True

    core.audio_service.subscribe(an_effect_callback)
    opened_meanwhile = len(opens.devices) > 0
    opens.let_go.set()

    assert not opened_meanwhile
    await eventually(AudioInputSource.stream_active)


async def test_the_idle_stop_does_not_hold_up_the_loop(
    opens: SlowOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.effects.audio.STREAM_IDLE_SECONDS", 0.0)
    core = a_core_on_this_loop()
    core.audio_service.subscribe(an_effect_callback)
    await eventually(AudioInputSource.stream_active)
    closed_on: list[str] = []
    stream = MagicMock()

    def close() -> None:
        closed_on.append(threading.current_thread().name)

    stream.close.side_effect = close
    monkeypatch.setattr(AudioInputSource, "_stream", stream)

    core.audio_service.unsubscribe(an_effect_callback)

    await eventually(lambda: len(closed_on) == 1)
    assert closed_on != [threading.current_thread().name]


class RescanWaits:
    """Stands in for sounddevice: PortAudio takes until let_go to restart."""

    def __init__(self) -> None:
        self.restarting = threading.Event()
        self.let_go = threading.Event()
        self.restarts = 0

    def _terminate(self) -> None:
        self.restarting.set()
        self.let_go.wait(timeout=10)

    def _initialize(self) -> None:
        self.restarts += 1


@pytest.mark.usefixtures("opens")
async def test_a_refresh_with_no_source_does_not_hold_up_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing has listened yet, so the service has no source to refresh
    the list in turn with. The listeners hear of the new list all the same."""
    core = a_core_on_this_loop()
    portaudio = RescanWaits()
    monkeypatch.setattr("ledfx.effects.audio.sd", portaudio)
    heard: list[AudioDeviceListChangedEvent] = []
    core.events.add_listener(heard.append, Event.AUDIO_DEVICE_LIST_CHANGED)

    core.audio_service.handle_device_list_change()
    restarted_meanwhile = portaudio.restarts > 0
    portaudio.let_go.set()

    assert not restarted_meanwhile
    await eventually(lambda: len(heard) == 1)
    assert portaudio.restarts == 1
    assert core.audio_service.source is None
