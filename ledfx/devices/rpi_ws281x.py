import atexit
import ctypes
import logging
import threading
from dataclasses import replace
from functools import cache
from typing import Annotated, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import COLOR_ORDER, LED_COUNT, WHITE_LEDS, Device
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputLost,
    OutputUnsupported,
)
from ledfx.devices.utils.rgbw_conversion import (
    RGB_MAPPING,
    WHITE_FUNCS_MAPPING,
    OutputMode,
)
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

try:
    from rpi_ws281x import (
        SK6812_STRIP_RGBW,
        WS2811_STRIP_RGB,
        PixelStrip,
    )

    rpi_supported = True
except ImportError:
    rpi_supported = False


# The strip's timing, as in the rpi-ws281x library's example:
# https://github.com/rpi-ws281x/rpi-ws281x-python/blob/50cc48bbb5d6ab2d205e58606892514a29571f5e/examples/strandtest.py#L20
LED_FREQ_HZ = 800000
LED_DMA = 10
LED_BRIGHTNESS = 255
LED_INVERT = False


# Held for each call into the library that begins, shows or frees a strip,
# whichever strip it is. The library isn't made for two threads at once: it
# keeps the time of the last frame in one place for all strips, and freeing a
# strip frees what a frame is read from. Python's interpreter lock saw to that
# as long as every call held it.
_LIBRARY_LOCK = threading.Lock()


def strip_colors(data: NDArray[np.generic]) -> NDArray[np.uint32]:
    """Each LED's color as the library takes it, from its 3 or 4 values:
    0xRRGGBB, or 0xWWRRGGBB."""
    values = np.clip(np.rint(data), 0, 255).astype(np.uint32)
    colors = np.zeros(len(values), dtype=np.uint32)
    red_green_blue_white = (16, 8, 0, 24)
    for channel, shift in zip(values.T, red_green_blue_white):
        colors |= channel << np.uint32(shift)
    return colors


class StripMemory:
    """A begun strip's colors in the library's own memory, and the library's
    function that shows them, called through ctypes.

    PixelStrip.show calls the same function, but keeps Python's interpreter
    lock while the function waits for the strip, so all of LedFx stands still:
    at least 9 ms for each frame of 300 LEDs, 30 ms with 1000. ctypes lets go
    of the lock."""

    def __init__(self, strip: "PixelStrip") -> None:
        """Raises ImportError, OSError, AttributeError or TypeError if this
        version of the library lacks something that is needed here. The caller
        holds _LIBRARY_LOCK."""
        import _rpi_ws281x

        self._strip = strip
        self._library = _rpi_ws281x
        self._render = ctypes.CDLL(_rpi_ws281x.__file__).ws2811_render
        self._render.argtypes = [ctypes.c_void_p]
        self._render.restype = ctypes.c_int
        address = int(_rpi_ws281x.ws2811_channel_t_leds_get(strip._channel))
        leds = (ctypes.c_uint32 * strip.numPixels()).from_address(address)
        self._colors = np.ctypeslib.as_array(leds)

    def show(self, colors: NDArray[np.uint32]) -> None:
        """Show the colors, on a strip that isn't freed. Raises RuntimeError
        as PixelStrip.show does. The caller holds _LIBRARY_LOCK."""
        count = min(len(colors), len(self._colors))
        self._colors[:count] = colors[:count]
        code = self._render(int(self._strip._leds))
        if code != 0:
            reason = self._library.ws2811_get_return_t_str(code)
            raise RuntimeError(f"ws2811_render failed with code {code} ({reason})")


@cache
def _warn_that_frames_hold_up_ledfx() -> None:
    """Say it once, however many strips begin."""
    _LOGGER.warning(
        "This version of the rpi-ws281x library can't show a frame without "
        "holding up the rest of LedFx. Long strips may slow down other lights"
    )


def begin_strip(strip: "PixelStrip") -> StripMemory | None:
    """Begin the strip, and have it freed at exit once it has begun. Returns
    its memory, or None if this version of the library has no way to it.
    Blocks: run it off the loop."""
    with _LIBRARY_LOCK:
        strip.begin()
        atexit.register(free_strip, strip)
        try:
            return StripMemory(strip)
        except (ImportError, OSError, AttributeError, TypeError) as error:
            _LOGGER.debug("No way to the strip's memory: %r", error)
    _warn_that_frames_hold_up_ledfx()
    return None


def free_strip(strip: "PixelStrip") -> None:
    """Free a begun strip's DMA channel and its memory now, rather than
    at exit, once the frame being shown is done. Blocks: run it off the loop.

    rpi-ws281x has no public close: from 4.3.0 (the pinned minimum) to
    5.0.0 (the locked version), PixelStrip registers its private _cleanup
    to run at exit, and it is called here. Only for a strip that began:
    after a failed ws2811_init, ws2811_fini dereferences NULL on every
    path. Check this call, and _connect's use of _cleanup, again when the
    library is upgraded."""
    with _LIBRARY_LOCK:
        strip._cleanup()


def is_freed(strip: "PixelStrip") -> bool:
    """Whether _cleanup has freed the strip: showing a frame would then crash
    Python. False for a version of the library that doesn't tell. The caller
    holds _LIBRARY_LOCK."""
    return getattr(strip, "_leds", strip) is None


class Ws281xOutput:
    """A begun PixelStrip: each frame is mapped to its color order and
    white mode, and shown. Without memory, frames go through PixelStrip's own
    methods, and hold up LedFx (StripMemory)."""

    def __init__(
        self,
        strip: "PixelStrip",
        memory: StripMemory | None,
        output_mode: OutputMode,
    ) -> None:
        self.strip = strip
        self.memory = memory
        self.output_mode = output_mode

    def send(self, frame: NDArray[np.generic]) -> None:
        colors = strip_colors(self.output_mode.apply(frame))
        try:
            with _LIBRARY_LOCK:
                if is_freed(self.strip):
                    # At exit, while the device still sends.
                    raise FrameDropped("the strip has been freed")
                if self.memory is not None:
                    self.memory.show(colors)
                else:
                    self._show_through_the_strip(colors)
        except RuntimeError as error:
            # ws2811_render failed: the supervisor frees the strip and
            # begins a new one, with backoff.
            raise OutputLost(
                str(error),
                told=Message(
                    "led_strip_stopped", "The LED strip stopped accepting frames."
                ),
            ) from error

    def _show_through_the_strip(self, colors: NDArray[np.uint32]) -> None:
        for index, color in enumerate(colors.tolist()):
            self.strip.setPixelColor(index, color)
        self.strip.show()

    def close(self) -> None:
        """Free the strip's DMA channel, so the next strip can begin. Blocks:
        run it off the loop."""
        free_strip(self.strip)


class RPI_WS281X(Device[Ws281xOutput]):
    """RPi WS281X/SK6812 device support"""

    NAME = "Raspberry Pi (WS281x)"
    SUMMARY = (
        "An LED strip wired to a Raspberry Pi's own pins, for models before the Pi 5."
    )
    NOT_TOLD = ("pixel_count",)
    # show() waits until the strip has its frame.
    SENDS_CAN_WAIT = True

    class Config(Device.Config):
        pixel_count: Annotated[int, OutputSetting(), LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        gpio_pin: Annotated[
            Literal[10, 12, 13, 18, 21],
            OutputSetting(),
            InForms(
                title="GPIO pin",
                help="The Raspberry Pi pin that the LEDs' data wire is connected to. These "
                "are GPIO numbers, not positions in the row of pins.",
            ),
        ] = Field(
            10,
            description="Raspberry Pi GPIO pin your LEDs are connected to",
            json_schema_extra={X_REQUIRED: True},
        )
        color_order: Annotated[
            str,
            OneOf(RGB_MAPPING),
            OutputSetting(),
            replace(COLOR_ORDER, advanced=False),
        ] = Field(
            "RGB",
            description="RGB data order mode, supported for physical hardware that just doesn't play by the rules",
        )
        white_mode: Annotated[
            str,
            OneOf(WHITE_FUNCS_MAPPING.keys()),
            OutputSetting(),
            replace(WHITE_LEDS, advanced=False),
        ] = Field(
            "None",
            description="White channel handling mode, if RGB leave as None. Commonly written as RGBW or RGBA",
        )

    config = TypedConfig(Config)

    @property
    @override
    def address(self) -> str:
        return f"GPIO {self.config.gpio_pin}"

    @override
    async def _connect(self, attempt: OpenAttempt) -> Ws281xOutput:
        """Begin a strip for the config, off the loop. Break-before-make:
        the old strip has freed the DMA channel before this begins."""
        if not rpi_supported:
            raise OutputUnsupported(
                "Unable to load ws281x module - are you on a Raspberry Pi?",
                told=Message(
                    "led_strip_not_supported",
                    "This device works only when LedFx runs on a Raspberry Pi. The library for its LED strips did not load here.",
                ),
            )
        white_mode = self.config.white_mode or "None"
        rgbw = white_mode != "None"
        if rgbw:
            strip_type = SK6812_STRIP_RGBW
        else:
            strip_type = WS2811_STRIP_RGB
        strip = PixelStrip(
            self.pixel_count,
            self.config.gpio_pin,
            LED_FREQ_HZ,
            LED_DMA,
            LED_INVERT,
            LED_BRIGHTNESS,
            1 if self.config.gpio_pin == 13 else 0,
            strip_type,
        )
        # The library has registered it to be freed at exit, which crashes
        # Python if it never begins: begin_strip registers it again.
        atexit.unregister(strip._cleanup)
        try:
            memory = await self._run_blocking(begin_strip, strip)
        except RuntimeError as error:
            # ws2811_init failed: no root, a pin the board cannot drive,
            # the onboard audio holding the PWM, or not a Raspberry Pi it
            # knows. None clears by retrying. The strip is not freed:
            # after a failed begin, freeing dereferences NULL on every
            # path (free_strip). Some paths leak the device struct and the
            # mailbox fd, once per config, as nothing can free them.
            raise OutputUnsupported(
                str(error),
                told=Message(
                    "led_strip_not_started",
                    "The LED strip could not be started. LedFx needs to run as root, on a pin that nothing else uses.",
                ),
            ) from error
        output_mode = OutputMode(self.config.color_order, white_mode)
        return Ws281xOutput(strip, memory, output_mode)

    @override
    async def _disconnect(self, output: Ws281xOutput) -> None:
        """Free the strip in the executor: that waits for a frame being
        shown, on this strip or on another."""
        await self._run_blocking(output.close)
