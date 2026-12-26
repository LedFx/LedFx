"""CI only: LedFx hears a real PortAudio input.

The tests hear fake inputs (tests/test_utilities/audio_input_guard.py), so this
is the one place where LedFx, sounddevice and PortAudio meet. The Linux test
job runs it on the monitor of the PulseAudio null sink that it makes:

    python -m tests.scripts.real_audio_input

It opens an audio input, which on your own machine can be a microphone. So it
runs only when LEDFX_CI_AUDIO_INPUT names the input, as that job does.
"""

import asyncio
import logging
import os
import sys
import time
from typing import Protocol

from ledfx import audio_devices
from ledfx.effects.audio import AudioInputSource
from ledfx.events import AudioDeviceListChangedEvent, Event, Events
from tests.test_utilities.fake_ledfx import fake_ledfx

THE_INPUT = "LEDFX_CI_AUDIO_INPUT"
TIMEOUT = 20.0  # longer than the idle stop's 5 s


class Blocks:
    """Listens as an audio effect does, and counts the blocks."""

    def __init__(self) -> None:
        self.count = 0

    def hear(self) -> None:
        self.count += 1

    async def wait_for_more(self) -> None:
        enough = self.count + 30  # half a second
        deadline = time.monotonic() + TIMEOUT
        while self.count < enough:
            if time.monotonic() > deadline:
                sys.exit(f"heard no audio within {TIMEOUT} s")
            await asyncio.sleep(0.05)


class Rescan:
    """Waits until LedFx has refreshed its list of devices."""

    def __init__(self) -> None:
        self.done = asyncio.Event()

    def heard(self, event: AudioDeviceListChangedEvent) -> None:
        self.done.set()


class DriverStream(Protocol):
    """The part of sounddevice's InputStream that the check reads."""

    @property
    def closed(self) -> bool: ...


def open_driver_stream() -> DriverStream:
    """The driver's stream, to see that LedFx closes it, and does not only
    let go of it."""
    stream = AudioInputSource._stream
    assert stream is not None
    assert not stream.closed
    return stream


async def check(name: str) -> None:
    inputs = audio_devices.input_devices()
    print("inputs:", inputs)
    # LedFx would fall back to the default input.
    if name not in inputs.values():
        sys.exit(f"there is no input {name!r}")
    ledfx = fake_ledfx({"audio": {"audio_device_name": name}})
    ledfx.loop = asyncio.get_running_loop()
    ledfx.thread_executor = None  # the loop's own
    ledfx.events = Events(ledfx)
    audio = ledfx.audio_service
    blocks = Blocks()

    audio.subscribe(blocks.hear)
    await blocks.wait_for_more()
    assert audio.active_device_name == name
    print("opened, and heard audio")

    before_the_rescan = open_driver_stream()
    old_list = audio_devices._portaudio_devices
    rescan = Rescan()
    ledfx.events.add_listener(rescan.heard, Event.AUDIO_DEVICE_LIST_CHANGED)
    audio.handle_device_list_change()
    await asyncio.wait_for(rescan.done.wait(), TIMEOUT)
    # The event comes after a failed refresh too, which keeps the old list.
    assert audio_devices._portaudio_devices is not old_list, "the refresh failed"
    assert before_the_rescan.closed
    await blocks.wait_for_more()
    assert audio.active_device_name == name
    print("heard audio after a refresh of the device list")

    idle = open_driver_stream()
    audio.unsubscribe(blocks.hear)
    deadline = time.monotonic() + TIMEOUT
    while audio.stream_active or not idle.closed:
        assert time.monotonic() < deadline, "the idle stream did not close"
        await asyncio.sleep(0.1)
    print("closed once nothing listened")

    audio.subscribe(blocks.hear)
    await blocks.wait_for_more()
    assert audio.active_device_name == name
    print("opened again, and heard audio")

    last = open_driver_stream()
    await audio.close()
    assert not audio.stream_active
    assert last.closed
    print("closed with LedFx")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if THE_INPUT not in os.environ:
        sys.exit(f"Refusing to open an audio input: {THE_INPUT} is not set.")
    asyncio.run(check(os.environ[THE_INPUT]))
