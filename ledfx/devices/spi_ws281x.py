"""WS2812B and SK6812 RGBW strips on the data pin (MOSI) of an SPI bus, written
through Linux's spidev driver. Works on a Raspberry Pi 5, whose pins the
rpi_ws281x library can't drive.

A strip has no clock wire: how long the data wire stays high says whether a
bit is 0 or 1. Each bit of color is sent as four SPI bits, high ones first,
and the SPI clock sets how long each lasts (StripTiming). The strip shows a
frame once the wire has been low for a while, so each frame ends in zeros.
"""

import logging
import math
import os
import struct
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms, OneOf, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LED_COUNT, WHITE_LEDS, Device
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.devices.utils.rgbw_conversion import (
    RGB_MAPPING,
    WHITE_FUNCS_MAPPING,
    OutputMode,
)
from ledfx.messages import Message

if sys.platform == "linux":
    import fcntl

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class StripTiming:
    """The SPI bits a kind of strip reads as a 0 and as a 1, and the clock
    to send them at.

    The kernel divides the bus's own clock by an even number, so the real
    clock is this one or a little slower: 3.23 MHz becomes 3.226 MHz on a
    Pi 5 (200 MHz / 62) and 3.205 MHz on a Pi whose core runs at 250 or 500
    MHz. Every time below is for those real clocks."""

    clock_hz: int
    zero: int
    one: int


# 0 is high for 310 ns and low for 930 ns, 1 the other way round. The
# WS2812B's data sheet allows 250-550 and 700-1000 ns for a 0, 650-950 and
# 300-600 ns for a 1. Asking for 3.2 MHz gives 3.125 MHz on a Pi 5: a 1 is
# then high for 960 ns. That is also too long, by their data sheets, for the
# first WS2812 (850 ns at most) and for an SK6812 without white LEDs (750 ns).
WS2812B = StripTiming(clock_hz=3_230_000, zero=0b1000, one=0b1110)
# For the SK6812 with white LEDs (RGBW). 0 is high for 330 ns and low for 980
# ns, 1 is high and low for 660 ns. Its data sheet allows 150-450 and 750-1050
# ns for a 0, 450-750 ns for both halves of a 1; a newer one wants a 1 high for
# at least 650 ns.
SK6812_RGBW = StripTiming(clock_hz=3_050_000, zero=0b1000, one=0b1100)

# How long the wire is low after a frame. The data sheets ask for 50 or 280
# us (WS2812B), and 80 or 200 us (SK6812).
RESET_S = 300e-6
# SPI bytes for one color of one LED: 8 bits, at 4 SPI bits each.
SPI_BYTES_PER_COLOR = 4
# The bus's first chip select, as in /dev/spidev0.0: a strip has no wire for
# it.
SPI_DEVICE = 0
# The most bytes the kernel takes in one write, and its default.
LARGEST_WRITE_FILE = Path("/sys/module/spidev/parameters/bufsiz")
DEFAULT_LARGEST_WRITE = 4096
# What the docs say to raise it to.
RAISED_LARGEST_WRITE = 32768
# The numbers of two ioctls, from Linux's linux/spi/spidev.h:
# _IOW('k', 1, __u8) and _IOW('k', 4, __u32).
SPI_IOC_WR_MODE = 0x40016B01
SPI_IOC_WR_MAX_SPEED_HZ = 0x40046B04


@dataclass(frozen=True)
class SpiPort:
    """An SPI bus that open_spi opened."""

    descriptor: int
    largest_write: int

    def write(self, sent: NDArray[np.uint8]) -> None:
        """Send the bytes, and return once they are on the wire. There is a
        pause after each largest_write of them: the kernel refuses more in one
        write."""
        for start in range(0, len(sent), self.largest_write):
            piece = sent[start : start + self.largest_write]
            written = os.write(self.descriptor, piece)
            if written != len(piece):
                raise OSError(f"only {written} of {len(piece)} bytes went out")

    def close(self) -> None:
        os.close(self.descriptor)


def open_spi(bus: int, clock_hz: int) -> SpiPort:
    """Open the SPI bus, and hold it until it is closed: raises
    BlockingIOError while another strip holds it. Blocks: run it off the
    loop."""
    descriptor = os.open(spi_path(bus), os.O_RDWR | os.O_CLOEXEC)
    try:
        # Linux lets any number of programs open a bus.
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.ioctl(descriptor, SPI_IOC_WR_MODE, struct.pack("=B", 0))
        fcntl.ioctl(descriptor, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("=I", clock_hz))
    except OSError:
        os.close(descriptor)
        raise
    return SpiPort(descriptor, largest_write())


def spi_path(bus: int) -> str:
    return f"/dev/spidev{bus}.{SPI_DEVICE}"


def largest_write() -> int:
    """The most bytes the kernel takes in one write. Blocks: run it off the
    loop."""
    try:
        return int(LARGEST_WRITE_FILE.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return DEFAULT_LARGEST_WRITE


def spi_patterns(timing: StripTiming) -> NDArray[np.uint8]:
    """The SPI bytes that send each of the 256 values of a color, highest
    bit first: one row a value, two of its bits in each byte."""
    values = np.arange(256, dtype=np.uint8)[:, np.newaxis]
    sent = np.where(np.unpackbits(values, axis=1) == 1, timing.one, timing.zero)
    return (sent[:, 0::2] << 4 | sent[:, 1::2]).astype(np.uint8)


class SpiStripOutput:
    """An open SPI bus with a strip on its data pin. A send returns once the
    whole frame is on the wire: about 30 us for an RGB LED, 42 us for an
    RGBW one."""

    def __init__(
        self, spi: SpiPort, output_mode: OutputMode, timing: StripTiming
    ) -> None:
        self.spi = spi
        self.output_mode = output_mode
        self.patterns = spi_patterns(timing)
        self.reset = np.zeros(math.ceil(RESET_S * timing.clock_hz / 8), dtype=np.uint8)

    def send(self, frame: NDArray[np.generic]) -> None:
        values = np.clip(np.rint(frame), 0, 255).astype(np.uint8)
        colors = self.output_mode.apply(values)
        sent = np.concatenate([self.patterns[colors].ravel(), self.reset])
        try:
            self.spi.write(sent)
        except OSError as error:
            raise OutputLost(str(error)) from error

    def close(self) -> None:
        self.spi.close()


class SPI_WS281X(Device[SpiStripOutput]):
    """WS2812B and SK6812 RGBW strips over SPI, for any Raspberry Pi"""

    NAME = "Raspberry Pi SPI (WS281x)"
    SUMMARY = "An LED strip wired to a Raspberry Pi's SPI pin, on any model."
    NOT_TOLD = ("pixel_count",)
    # An SPI write waits until the strip has its frame.
    SENDS_CAN_WAIT = True

    class Config(Device.Config):
        pixel_count: Annotated[int, OutputSetting(), LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        spi_bus: Annotated[
            Literal[0, 1],
            OutputSetting(),
            InForms(
                title="SPI bus",
                help="Where the LEDs' data wire is connected. Bus 0 is GPIO 10 (pin "
                "19). Bus 1 is GPIO 20 (pin 38), and needs extra setup.",
            ),
        ] = Field(
            0,
            description="SPI bus the LEDs are connected to: bus 0 is GPIO 10 (pin 19), bus 1 is GPIO 20 (pin 38) and needs extra setup",
            json_schema_extra={X_REQUIRED: True},
        )
        color_order: Annotated[
            str,
            OneOf(RGB_MAPPING),
            OutputSetting(),
            InForms(
                title="Color order",
                help="The order in which the LEDs expect red, green and blue. GRB is "
                "right for most strips; try another one if colors are swapped.",
            ),
        ] = Field(
            "GRB",
            description="Order the strip takes its colors in, GRB for most strips. White always comes last",
        )
        white_mode: Annotated[
            str,
            OneOf(WHITE_FUNCS_MAPPING.keys()),
            OutputSetting(),
            replace(
                WHITE_LEDS,
                help="For RGBW strips such as the SK6812, which have white LEDs beside the "
                'red, green and blue ones. For a WS2812B strip, leave this at "No white '
                'LEDs".',
                advanced=False,
            ),
        ] = Field(
            "None",
            description="None for an RGB strip (WS2812B). For an RGBW strip (SK6812), how its white LED is used: Zero leaves it off, Brighter adds it to the colors, Accurate replaces the white in them",
        )

    config = TypedConfig(Config)

    @property
    @override
    def address(self) -> str:
        return spi_path(self.config.spi_bus)

    @override
    async def _connect(self, attempt: OpenAttempt) -> SpiStripOutput:
        if sys.platform != "linux":
            raise OutputUnsupported(
                "spidev is only for Linux",
                told=Message(
                    "spi_not_supported",
                    "This device works only when LedFx runs on a Raspberry Pi, or on another Linux computer with an SPI bus.",
                ),
            )
        with self.device_lock:
            config = self.config
            address = self.address
        output_mode = OutputMode(config.color_order, config.white_mode)
        timing = WS2812B if config.white_mode == "None" else SK6812_RGBW
        try:
            spi = await self._run_blocking(
                open_spi, config.spi_bus, timing.clock_hz, discard=SpiPort.close
            )
        except FileNotFoundError as error:
            if config.spi_bus == 0:
                raise OutputNotReady(
                    f"there is no {address}",
                    told=Message(
                        "spi_turned_off",
                        "SPI is turned off. On a Raspberry Pi, turn it on with 'sudo raspi-config', under Interface Options.",
                    ),
                ) from error
            raise OutputNotReady(
                f"there is no {address}",
                told=Message(
                    "spi_bus_1_turned_off",
                    "SPI bus 1 is turned off. On a Raspberry Pi, add dtoverlay=spi1-1cs to /boot/firmware/config.txt and restart it.",
                ),
            ) from error
        except PermissionError as error:
            raise OutputNotReady(
                f"no permission to open {address}",
                told=Message(
                    "spi_not_allowed",
                    "LedFx isn't allowed to use SPI. Add the user it runs as to the "
                    "spi group, log that user out and back in, and restart LedFx.",
                ),
            ) from error
        except BlockingIOError as error:
            raise OutputNotReady(
                f"another strip holds {address}",
                told=Message(
                    "spi_bus_in_use",
                    "Another strip already uses this SPI bus. Put this one on the other bus, or remove the other strip.",
                ),
            ) from error
        except OSError as error:
            raise OutputNotReady(
                f"{address} could not be opened: {error}",
                told=Message("spi_bus_not_opened", "The SPI bus could not be opened."),
            ) from error
        limit = spi.largest_write
        bytes_per_led = output_mode.channels_per_pixel * SPI_BYTES_PER_COLOR
        if config.pixel_count * bytes_per_led > limit:
            advice = ""
            if limit < RAISED_LARGEST_WRITE:
                advice = (
                    f". For up to {RAISED_LARGEST_WRITE // bytes_per_led} LEDs on a "
                    f"Raspberry Pi, add spidev.bufsiz={RAISED_LARGEST_WRITE} to the "
                    "line in /boot/firmware/cmdline.txt and restart it"
                )
            _LOGGER.warning(
                "Device %s: %s LEDs go out over SPI without a pause, and this "
                "strip has %s: the LEDs after that may flicker%s",
                self.log_name,
                limit // bytes_per_led,
                config.pixel_count,
                advice,
            )
        return SpiStripOutput(spi, output_mode, timing)
