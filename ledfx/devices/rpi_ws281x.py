import atexit
import logging
from typing import Annotated, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import Device
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputUnsupported,
)
from ledfx.devices.utils.rgbw_conversion import (
    RGB_MAPPING,
    WHITE_FUNCS_MAPPING,
    OutputMode,
)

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


def rgb_colour(colour: NDArray[np.generic]) -> int:
    """A 24-bit colour: R, G, B."""
    return (round(colour[0]) << 16) | (round(colour[1]) << 8) | round(colour[2])


def rgbw_colour(colour: NDArray[np.generic]) -> int:
    """A 32-bit colour: W, R, G, B."""
    return (
        (round(colour[3]) << 24)
        | (round(colour[0]) << 16)
        | (round(colour[1]) << 8)
        | round(colour[2])
    )


def begin_strip(strip: "PixelStrip") -> None:
    """Begin the strip, and have it freed at exit once it has begun.
    Blocks: run it off the loop."""
    strip.begin()
    atexit.register(strip._cleanup)


def free_strip(strip: "PixelStrip") -> None:
    """Free a begun strip's DMA channel and its memory now, rather than
    at exit.

    rpi-ws281x has no public close: from 4.3.0 (the pinned minimum) to
    5.0.0 (the locked version), PixelStrip registers its private _cleanup
    to run at exit, and it is called here. Only for a strip that began:
    after a failed ws2811_init, ws2811_fini dereferences NULL on every
    path. Check this call, and _connect's use of _cleanup, again when the
    library is upgraded."""
    strip._cleanup()


class Ws281xOutput:
    """A begun PixelStrip: each frame is mapped to its colour order and
    white mode, and shown."""

    def __init__(
        self, strip: "PixelStrip", output_mode: OutputMode, rgbw: bool
    ) -> None:
        self.strip = strip
        self.output_mode = output_mode
        self.rgbw = rgbw

    def send(self, frame: NDArray[np.generic]) -> None:
        data = self.output_mode.apply(frame)
        for index, colour in enumerate(data):
            if self.rgbw:
                self.strip.setPixelColor(index, rgbw_colour(colour))
            else:
                self.strip.setPixelColor(index, rgb_colour(colour))
        try:
            self.strip.show()
        except RuntimeError as error:
            # ws2811_render failed: the supervisor frees the strip and
            # begins a new one, with backoff.
            raise OutputLost(
                str(error), told="The LED strip stopped taking frames"
            ) from error

    def close(self) -> None:
        """Free the strip's DMA channel, so the next strip can begin."""
        free_strip(self.strip)


class RPI_WS281X(Device[Ws281xOutput]):
    """RPi WS281X/SK6812 device support"""

    NAME = "Raspberry Pi (WS281x)"
    SUMMARY = "An LED strip on a Raspberry Pi's own pins, for models before the Pi 5."
    # show() waits until the strip has its frame.
    SENDS_CAN_WAIT = True

    class Config(Device.Config):
        pixel_count: Annotated[int, OutputSetting()] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        gpio_pin: Annotated[Literal[10, 12, 13, 18, 21], OutputSetting()] = Field(
            10,
            description="Raspberry Pi GPIO pin your LEDs are connected to",
            json_schema_extra={X_REQUIRED: True},
        )
        color_order: Annotated[str, OneOf(RGB_MAPPING), OutputSetting()] = Field(
            "RGB",
            description="RGB data order mode, supported for physical hardware that just doesn't play by the rules",
        )
        white_mode: Annotated[
            str, OneOf(WHITE_FUNCS_MAPPING.keys()), OutputSetting()
        ] = Field(
            "None",
            description="White channel handling mode, if RGB leave as None. Commonly written as RGBW or RGBA",
        )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "RPi_WS281X"

    @override
    async def _connect(self, attempt: OpenAttempt) -> Ws281xOutput:
        """Begin a strip for the config, off the loop. Break-before-make:
        the old strip has freed the DMA channel before this begins."""
        if not rpi_supported:
            raise OutputUnsupported(
                "Unable to load ws281x module - are you on a Raspberry Pi?",
                told="The library for LED strips did not load. It needs a Raspberry Pi",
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
            await self._run_blocking(begin_strip, strip)
        except RuntimeError as error:
            # ws2811_init failed: no root, a pin the board cannot drive,
            # the onboard audio holding the PWM, or not a Raspberry Pi it
            # knows. None clears by retrying. The strip is not freed:
            # after a failed begin, freeing dereferences NULL on every
            # path (free_strip). Some paths leak the device struct and the
            # mailbox fd, once per config, as nothing can free them.
            raise OutputUnsupported(
                str(error),
                told="The LED strip could not be started. LedFx needs to run as "
                "root, on a pin that nothing else uses",
            ) from error
        output_mode = OutputMode(self.config.color_order, white_mode)
        return Ws281xOutput(strip, output_mode, rgbw)
