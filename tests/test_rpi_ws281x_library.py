"""Frames through the real rpi-ws281x library, on a computer that is no
Raspberry Pi: its own C code writes them for the wire, into memory that stands
in for the Pi's. Nothing is sent, as that takes the Pi's hardware."""

import atexit
import ctypes
import itertools
import logging
import threading
import time
from contextlib import AbstractContextManager
from unittest.mock import patch

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

pytest.importorskip("_rpi_ws281x", reason="the library is for Linux only")

from _rpi_ws281x import SK6812_STRIP_RGBW, WS2811_STRIP_RGB
from rpi_ws281x import PixelStrip

from ledfx.devices.output_supervisor import FrameDropped, OutputLost
from ledfx.devices.rpi_ws281x import (
    RPI_WS281X,
    Ws281xOutput,
    _warn_that_frames_hold_up_ledfx,
    begin_strip,
)
from ledfx.devices.utils.rgbw_conversion import (
    RGB_MAPPING,
    WHITE_FUNCS_MAPPING,
    OutputMode,
)
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import flush_and_wait, settle
from tests.test_utilities.sentences import key_of

# How long a strip that is made to wait takes for its frame.
LONG_FRAME_S = 0.5

# From lib/ws2811.c and lib/dma.h.
DRIVER_MODE_PWM = 1
DMA_ACTIVE = 1 << 0
DMA_ERROR = 1 << 8


class ChannelStruct(ctypes.Structure):
    """ws2811_channel_t, in lib/ws2811.h."""

    _fields_ = [
        ("gpionum", ctypes.c_int),
        ("invert", ctypes.c_int),
        ("count", ctypes.c_int),
        ("strip_type", ctypes.c_int),
        ("leds", ctypes.c_void_p),
        ("brightness", ctypes.c_uint8),
        ("wshift", ctypes.c_uint8),
        ("rshift", ctypes.c_uint8),
        ("gshift", ctypes.c_uint8),
        ("bshift", ctypes.c_uint8),
        ("gamma", ctypes.c_void_p),
    ]


class StripStruct(ctypes.Structure):
    """ws2811_t, in lib/ws2811.h."""

    _fields_ = [
        ("render_wait_time", ctypes.c_uint64),
        ("device", ctypes.c_void_p),
        ("rpi_hw", ctypes.c_void_p),
        ("freq", ctypes.c_uint32),
        ("dmanum", ctypes.c_int),
        ("channel", ChannelStruct * 2),
    ]


class DeviceStruct(ctypes.Structure):
    """The start of ws2811_device, in lib/ws2811.c, and room for the rest."""

    _fields_ = [
        ("driver_mode", ctypes.c_int),
        ("pxl_raw", ctypes.c_void_p),
        ("dma", ctypes.c_void_p),
        ("rest", ctypes.c_uint8 * 512),
    ]


class StripWithoutAPi(PixelStrip):
    """A strip whose begin gives the library plain memory for the colors,
    the bytes for the wire and the DMA registers, in place of ws2811_init."""

    @override
    def begin(self) -> None:
        count = self.numPixels()
        self.leds = (ctypes.c_uint32 * count)()
        # Four colors of 3 bytes for each LED, for each of two channels.
        self.wire = (ctypes.c_uint8 * (count * 4 * 3 * 2 + 64))()
        self.dma = (ctypes.c_uint32 * 9)()
        self.device = DeviceStruct(
            driver_mode=DRIVER_MODE_PWM,
            pxl_raw=ctypes.addressof(self.wire),
            dma=ctypes.addressof(self.dma),
        )
        self.struct = StripStruct.from_address(int(self._leds))
        self.struct.device = ctypes.addressof(self.device)
        channel = self.struct.channel[0]
        channel.leds = ctypes.addressof(self.leds)
        channel.wshift = channel.strip_type >> 24 & 0xFF
        channel.rshift = channel.strip_type >> 16 & 0xFF
        channel.gshift = channel.strip_type >> 8 & 0xFF
        channel.bshift = channel.strip_type & 0xFF
        self.had_its_frame_when_freed: bool | None = None

    @override
    def _cleanup(self) -> None:
        self.had_its_frame_when_freed = self.has_its_frame
        self._leds = None
        self._channel = None

    @property
    def has_its_frame(self) -> bool:
        """Whether the library has started the DMA, its last step."""
        return bool(self.dma[0] & DMA_ACTIVE)

    def finish_frame(self) -> None:
        """The DMA is done, as a Pi's is a little later."""
        self.dma[0] = 0

    def make_next_frame_wait(self) -> None:
        """Have the library wait LONG_FRAME_S for the strip before the next
        frame, from the last one on. It does so itself for a long strip."""
        self.finish_frame()
        self.struct.render_wait_time = int(LONG_FRAME_S * 1e6)


def strip_without_a_pi(pixels: int, white_mode: str = "None") -> StripWithoutAPi:
    strip_type = WS2811_STRIP_RGB if white_mode == "None" else SK6812_STRIP_RGBW
    strip = StripWithoutAPi(pixels, 18, 800000, 10, False, 255, 0, strip_type)
    atexit.unregister(strip._cleanup)
    return strip


def begun_output(
    strip: StripWithoutAPi, color_order: str = "RGB", white_mode: str = "None"
) -> Ws281xOutput:
    memory = begin_strip(strip)
    return Ws281xOutput(strip, memory, OutputMode(color_order, white_mode))


def show_as_before(
    strip: StripWithoutAPi,
    color_order: str,
    white_mode: str,
    frame: NDArray[np.float64],
) -> None:
    """How LedFx showed a frame until it wrote to the library's memory."""
    for index, color in enumerate(OutputMode(color_order, white_mode).apply(frame)):
        packed = (round(color[0]) << 16) | (round(color[1]) << 8) | round(color[2])
        if white_mode != "None":
            packed |= round(color[3]) << 24
        strip.setPixelColor(index, packed)
    strip.show()


def random_frame(pixels: int) -> NDArray[np.float64]:
    """Colors of all kinds, halves among them: they round to even."""
    frame = np.random.default_rng(1).uniform(0, 255, (pixels, 3))
    frame[::3] = np.floor(frame[::3]) + 0.5
    frame[0] = 0
    frame[1] = 255
    return frame


def a_library_without_render() -> AbstractContextManager[object]:
    return patch("ledfx.devices.rpi_ws281x.ctypes.CDLL", return_value=object())


@pytest.mark.parametrize(
    ("color_order", "white_mode"),
    itertools.product(RGB_MAPPING, WHITE_FUNCS_MAPPING),
)
@pytest.mark.parametrize("library_has_render", [True, False])
def test_the_strip_gets_the_same_bytes_as_before(
    color_order: str, white_mode: str, library_has_render: bool
) -> None:
    frame = random_frame(100)
    before = strip_without_a_pi(100, white_mode)
    before.begin()
    show_as_before(before, color_order, white_mode, frame)

    strip = strip_without_a_pi(100, white_mode)
    if library_has_render:
        output = begun_output(strip, color_order, white_mode)
    else:
        with a_library_without_render():
            output = begun_output(strip, color_order, white_mode)
    assert (output.memory is not None) == library_has_render
    output.send(frame)

    assert bytes(strip.leds) == bytes(before.leds)
    assert bytes(strip.wire) == bytes(before.wire)
    assert any(strip.wire)


@pytest.mark.parametrize("pixels_in_frame", [2, 6])
def test_a_frame_of_another_length_fills_what_it_can(pixels_in_frame: int) -> None:
    strip = strip_without_a_pi(4)
    output = begun_output(strip)
    output.send(np.full((pixels_in_frame, 3), 1.0))
    lit = min(pixels_in_frame, 4)
    assert list(strip.leds) == [0x010101] * lit + [0] * (4 - lit)


def test_values_out_of_range_are_limited() -> None:
    strip = strip_without_a_pi(2)
    output = begun_output(strip)
    output.send(np.array([[-5.0, 300.0, 1.0], [300.0, -5.0, 2.0]]))
    assert list(strip.leds) == [0x00FF01, 0xFF0002]


def test_python_goes_on_while_the_library_waits_for_the_strip() -> None:
    strip = strip_without_a_pi(4)
    output = begun_output(strip)
    output.send(np.zeros((4, 3)))
    strip.make_next_frame_wait()

    sending = threading.Thread(target=output.send, args=[np.ones((4, 3))])
    sending.start()
    turns = 0
    while sending.is_alive():
        time.sleep(0.005)
        turns += 1

    assert strip.has_its_frame
    # Two at most, when the library keeps the interpreter lock.
    assert turns > 10


def start_long_frame(strip: StripWithoutAPi, output: Ws281xOutput) -> threading.Thread:
    """Send a frame from a thread, and return while the library waits."""
    output.send(np.zeros((4, 3)))
    strip.make_next_frame_wait()
    sending = threading.Thread(target=output.send, args=[np.ones((4, 3))])
    sending.start()
    deadline = time.monotonic() + 5
    while strip.leds[0] == 0:
        assert time.monotonic() < deadline, "the frame did not start"
        time.sleep(0.001)
    return sending


def test_a_second_strip_waits_until_the_first_has_its_frame() -> None:
    first, second = strip_without_a_pi(4), strip_without_a_pi(4)
    first_output, second_output = begun_output(first), begun_output(second)
    sending = start_long_frame(first, first_output)
    second_output.send(np.ones((4, 3)))
    assert first.has_its_frame
    assert second.has_its_frame
    sending.join()


def test_a_strip_is_freed_after_its_frame() -> None:
    strip = strip_without_a_pi(4)
    output = begun_output(strip)
    sending = start_long_frame(strip, output)
    output.close()
    assert strip.had_its_frame_when_freed
    sending.join()


def test_a_strip_begins_after_another_ones_frame() -> None:
    first, second = strip_without_a_pi(4), strip_without_a_pi(4)
    sending = start_long_frame(first, begun_output(first))
    begin_strip(second)
    assert first.has_its_frame
    sending.join()


@pytest.mark.parametrize("library_has_render", [True, False])
def test_a_frame_for_a_freed_strip_is_dropped(library_has_render: bool) -> None:
    """At exit a strip is freed while its device may still send."""
    strip = strip_without_a_pi(4)
    if library_has_render:
        output = begun_output(strip)
    else:
        with a_library_without_render():
            output = begun_output(strip)
    output.close()
    with pytest.raises(FrameDropped):
        output.send(np.ones((4, 3)))


def test_an_error_code_tells_what_it_told_before() -> None:
    strip = strip_without_a_pi(4)
    output = begun_output(strip)
    strip.dma[0] = DMA_ERROR
    with pytest.raises(RuntimeError) as before:
        strip.show()
    with pytest.raises(OutputLost) as lost:
        output.send(np.ones((4, 3)))
    assert str(lost.value) == str(before.value)
    assert str(lost.value) == "ws2811_render failed with code -10 (DMA error)"
    assert key_of(lost.value.told) == "led_strip_stopped"


async def test_a_device_shows_its_frames_through_the_memory() -> None:
    config = RPI_WS281X.Config.model_validate(
        {"name": "strip", "pixel_count": 2, "gpio_pin": 18, "color_order": "GRB"}
    )
    with patch("ledfx.devices.rpi_ws281x.PixelStrip", StripWithoutAPi):
        device = RPI_WS281X(device_context(), config)
        device.activate()
        await settle(device)
        output = device._supervisor.output
        assert output is not None and output.memory is not None
        strip = output.strip
        assert isinstance(strip, StripWithoutAPi)
        flush_and_wait(device, np.array([[1.0, 2.0, 3.0], [255.0, 0.0, 0.0]]))
        assert list(strip.leds) == [0x020103, 0x00FF00]
        await device.async_shutdown()
    assert strip.had_its_frame_when_freed


def test_a_library_without_render_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _warn_that_frames_hold_up_ledfx.cache_clear()
    with a_library_without_render(), caplog.at_level(logging.WARNING):
        begun_output(strip_without_a_pi(4))
        begun_output(strip_without_a_pi(4))
    assert len(caplog.messages) == 1
