"""An RPi WS281X strip on the Device output lifecycle: begun off the event
loop when its output opens, each frame shown in its color order and white
mode, and freed before a strip for a new config begins."""

import asyncio
import atexit
import logging
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from unittest.mock import patch

import numpy as np
import pytest

from ledfx.devices.rpi_ws281x import RPI_WS281X, _warn_that_frames_hold_up_ledfx
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import (
    flush_and_wait,
    reason_offline,
    settle,
    use_fast_retries,
)


class StripRecord:
    """What the FakeStrips were asked to do, in order."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.events: list[str] = []
        self.colors: list[int] = []
        self.begun_on: list[threading.Thread] = []
        self.freed_on: list[threading.Thread] = []
        # Raised by each begin, and each show, if set.
        self.begin_error: RuntimeError | None = None
        self.show_error: RuntimeError | None = None
        # Each begin waits for it.
        self.may_begin = threading.Event()
        self.may_begin.set()


STRIPS = StripRecord()


class ExitCalls:
    """Stands in for atexit: what is still waiting to run at exit."""

    def __init__(self) -> None:
        self.waiting: list[Callable[[], None]] = []

    def register(self, function: Callable[..., None], *args: object) -> None:
        self.waiting.append(partial(function, *args) if args else function)

    def unregister(self, function: Callable[[], None]) -> None:
        self.waiting.remove(function)


class FakeStrip:
    """Stands in for rpi_ws281x.PixelStrip: records into STRIPS. It has no
    memory to write colors into, as a version of the library that LedFx
    doesn't know: frames go through its methods."""

    def __init__(
        self,
        num: int,
        pin: int,
        freq_hz: int,
        dma: int,
        invert: bool,
        brightness: int,
        channel: int,
        strip_type: int,
    ) -> None:
        self.pin = pin
        # As the library does, to free the strip at exit.
        atexit.register(self._cleanup)
        STRIPS.events.append(f"new {num} pixels on pin {pin} channel {channel}")

    def begin(self) -> None:
        STRIPS.begun_on.append(threading.current_thread())
        STRIPS.events.append(f"begin pin {self.pin}")
        assert STRIPS.may_begin.wait(3), "the test did not let the strip begin"
        if STRIPS.begin_error is not None:
            raise STRIPS.begin_error

    def setPixelColor(self, index: int, color: int) -> None:
        STRIPS.colors.append(color)

    def show(self) -> None:
        if STRIPS.show_error is not None:
            raise STRIPS.show_error
        STRIPS.events.append("show")

    def _cleanup(self) -> None:
        STRIPS.freed_on.append(threading.current_thread())
        STRIPS.events.append(f"cleanup pin {self.pin}")


# The library's strip types; made up, since the library is only
# installed on a Raspberry Pi.
FAKE_RGB_STRIP = 1
FAKE_RGBW_STRIP = 2


@contextmanager
def a_raspberry_pi() -> Generator[None, None, None]:
    """The rpi-ws281x library's names, faked: they are missing where it is
    not installed (Windows, macOS)."""
    STRIPS.clear()
    with (
        patch("ledfx.devices.rpi_ws281x.rpi_supported", True),
        patch("ledfx.devices.rpi_ws281x.PixelStrip", FakeStrip, create=True),
        patch("ledfx.devices.rpi_ws281x.WS2811_STRIP_RGB", FAKE_RGB_STRIP, create=True),
        patch(
            "ledfx.devices.rpi_ws281x.SK6812_STRIP_RGBW", FAKE_RGBW_STRIP, create=True
        ),
    ):
        yield


def strip_device(white_mode: str = "None") -> RPI_WS281X:
    config = RPI_WS281X.Config.model_validate(
        {"name": "strip", "pixel_count": 2, "gpio_pin": 18, "white_mode": white_mode}
    )
    return RPI_WS281X(device_context(), config)


async def test_a_strip_is_begun_off_the_loop_and_shows_each_frame() -> None:
    with a_raspberry_pi():
        device = strip_device()
        assert STRIPS.events == []
        device.activate()
        await settle(device)
        flush_and_wait(device, np.array([[1.0, 2.0, 3.0], [255.0, 0.0, 0.0]]))
        assert device.online
        assert STRIPS.begun_on != [threading.current_thread()]
        assert STRIPS.events == [
            "new 2 pixels on pin 18 channel 0",
            "begin pin 18",
            "show",
        ]
        assert STRIPS.colors == [0x010203, 0xFF0000]
        await device.async_shutdown()


async def test_an_rgbw_strip_gets_32_bit_colors() -> None:
    with a_raspberry_pi():
        device = strip_device(white_mode="Accurate")
        device.activate()
        await settle(device)
        flush_and_wait(device, np.array([[255.0, 255.0, 255.0], [0.0, 0.0, 0.0]]))
        assert STRIPS.colors[0] >> 24 == 255
        assert STRIPS.colors[1] == 0
        await device.async_shutdown()


async def test_a_new_pin_frees_the_old_strip_before_the_new_one_begins() -> None:
    with a_raspberry_pi():
        device = strip_device()
        device.activate()
        await settle(device)
        device.update_config({"gpio_pin": 13})
        await settle(device)
        assert STRIPS.events == [
            "new 2 pixels on pin 18 channel 0",
            "begin pin 18",
            "cleanup pin 18",
            "new 2 pixels on pin 13 channel 1",
            "begin pin 13",
        ]
        await device.async_shutdown()
        assert STRIPS.events[-1] == "cleanup pin 13"
        # Freeing a strip waits for the frame being shown.
        assert threading.current_thread() not in STRIPS.freed_on


async def test_a_library_without_a_way_to_its_memory_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _warn_that_frames_hold_up_ledfx.cache_clear()
    with (
        a_raspberry_pi(),
        caplog.at_level(logging.WARNING, logger="ledfx.devices.rpi_ws281x"),
    ):
        device = strip_device()
        device.activate()
        await settle(device)
        device.update_config({"gpio_pin": 13})
        await settle(device)
        assert STRIPS.events.count("begin pin 13") == 1
        await device.async_shutdown()
    [warning] = caplog.messages
    assert "without holding up the rest of LedFx" in warning


async def test_without_the_ws281x_module_the_strip_is_offline() -> None:
    with patch("ledfx.devices.rpi_ws281x.rpi_supported", False):
        device = strip_device()
        device.activate()
        await settle(device)
        assert reason_offline(device) == (
            "This device works only when LedFx runs on a Raspberry Pi. The library for its LED strips did not load here."
        )
        await device.async_shutdown()


async def test_a_strip_that_will_not_begin_waits_for_a_config_change(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ws2811_init fails for want of root, a pin the board cannot drive,
    or the onboard audio holding the PWM: retrying cannot fix any of
    them."""
    use_fast_retries(monkeypatch)
    with (
        a_raspberry_pi(),
        caplog.at_level(logging.WARNING, logger="ledfx.devices"),
    ):
        STRIPS.begin_error = RuntimeError("ws2811_init failed with code -5")
        device = strip_device()
        device.activate()
        await settle(device)
        # Past the supervisor's retry delays: not begun again.
        await asyncio.sleep(0.3)
        assert STRIPS.events.count("begin pin 18") == 1
        assert reason_offline(device) == (
            "The LED strip could not be started. LedFx needs to run as root, on a pin that nothing else uses."
        )
        await device.async_shutdown()
    # Unsupported, not a bug: no traceback.
    assert all(record.exc_info is None for record in caplog.records)


async def test_a_strip_that_fails_to_show_is_freed_and_begun_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    with a_raspberry_pi():
        device = strip_device()
        device.activate()
        await settle(device)
        STRIPS.show_error = RuntimeError("ws2811_render failed with code -1")
        flush_and_wait(device, np.array([[1.0, 2.0, 3.0], [255.0, 0.0, 0.0]]))
        assert reason_offline(device) == "The LED strip stopped taking frames."
        async with asyncio.timeout(2):
            while STRIPS.events.count("begin pin 18") < 2:
                await asyncio.sleep(0.01)
        assert STRIPS.events[:3] == [
            "new 2 pixels on pin 18 channel 0",
            "begin pin 18",
            "cleanup pin 18",
        ]
        await device.async_shutdown()


@contextmanager
def recorded_exit_calls() -> Generator[ExitCalls, None, None]:
    exit_calls = ExitCalls()
    with (
        patch(f"{__name__}.atexit", exit_calls),
        patch("ledfx.devices.rpi_ws281x.atexit", exit_calls),
    ):
        yield exit_calls


async def test_a_strip_that_began_is_freed_at_exit() -> None:
    with a_raspberry_pi(), recorded_exit_calls() as exit_calls:
        device = strip_device()
        device.activate()
        await settle(device)
        [free_at_exit] = exit_calls.waiting
        free_at_exit()
        assert STRIPS.events[-1] == "cleanup pin 18"
        await device.async_shutdown()


async def test_a_strip_that_fails_to_begin_after_a_cancel_is_not_freed_at_exit() -> (
    None
):
    """The core cancels an open that outlasts shutdown's wait: the open
    then ends cancelled, whatever begin raises."""
    with a_raspberry_pi(), recorded_exit_calls() as exit_calls:
        STRIPS.begin_error = RuntimeError("ws2811_init failed with code -5")
        STRIPS.may_begin.clear()
        device = strip_device()
        device.activate()
        async with asyncio.timeout(2):
            while "begin pin 18" not in STRIPS.events:
                await asyncio.sleep(0.01)
        opening = asyncio.all_tasks() - {asyncio.current_task()}
        for task in opening:
            task.cancel()
        await asyncio.sleep(0.05)
        STRIPS.may_begin.set()
        await asyncio.wait(opening, timeout=2)
        assert exit_calls.waiting == []


async def test_a_strip_that_did_not_begin_is_not_freed_at_exit() -> None:
    """Freeing such a strip crashes Python (SIGSEGV)."""
    with a_raspberry_pi(), recorded_exit_calls() as exit_calls:
        STRIPS.begin_error = RuntimeError("ws2811_init failed with code -5")
        device = strip_device()
        device.activate()
        await settle(device)
        assert "begin pin 18" in STRIPS.events
        assert exit_calls.waiting == []
        await device.async_shutdown()
