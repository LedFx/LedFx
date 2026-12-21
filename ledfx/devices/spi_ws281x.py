import logging
from typing import Annotated, Literal, Protocol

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
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.devices.utils.rgbw_conversion import (
    RGB_MAPPING,
    WHITE_FUNCS_MAPPING,
    OutputMode,
)

_LOGGER = logging.getLogger(__name__)

try:
    import spidev

    spidev_installed = True
except ImportError:
    spidev_installed = False

LED_FREQ_HZ = 800000
SPI_DEVICE = 0
# The SPI bits sent for a 0 and a 1.
ZERO = 0b1000
ONE = 0b1110


class SpiPort(Protocol):
    """What is used of an open spidev.SpiDev."""

    def writebytes2(self, values: NDArray[np.uint8], /) -> None: ...

    def close(self) -> None: ...


def spi_patterns() -> NDArray[np.uint8]:
    """The four SPI bytes that send each of the 256 values of a colour,
    highest bit first: one SPI byte holds two of its bits."""
    bits = np.unpackbits(np.arange(256, dtype=np.uint8)[:, np.newaxis], axis=1)
    sent = np.where(bits == 1, ONE, ZERO)
    return (sent[:, 0::2] << 4 | sent[:, 1::2]).astype(np.uint8)


def open_spi(bus: int) -> SpiPort:
    """Open the SPI bus at four SPI bits for each bit of colour. Blocks: run
    it off the loop."""
    spi = spidev.SpiDev()
    try:
        spi.open(bus, SPI_DEVICE)
        spi.mode = 0
        spi.max_speed_hz = 4 * LED_FREQ_HZ
    except OSError:
        spi.close()
        raise
    return spi


def close_spi(spi: SpiPort) -> None:
    """Close a port open_spi opened, for which no output was made."""
    spi.close()


class SpiStripOutput:
    """An open SPI bus with a strip on its data pin (MOSI)."""

    def __init__(self, spi: SpiPort, output_mode: OutputMode) -> None:
        self.spi = spi
        self.output_mode = output_mode
        self.patterns = spi_patterns()

    def send(self, frame: NDArray[np.generic]) -> None:
        values = np.clip(np.rint(frame), 0, 255).astype(np.uint8)
        colours = self.output_mode.apply(values)
        try:
            self.spi.writebytes2(self.patterns[colours].ravel())
        except OSError as error:
            raise OutputLost(str(error)) from error

    def close(self) -> None:
        self.spi.close()


class SPI_WS281X(Device[SpiStripOutput]):
    """RPi WS281X device support via SPI (works with RPi 5)"""

    NAME = "Raspberry Pi SPI (WS281x)"

    class Config(Device.Config):
        pixel_count: Annotated[int, OutputSetting()] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        spi_bus: Annotated[Literal[0, 1], OutputSetting()] = Field(
            0,
            description="Raspberry Pi SPI bus the LEDs are connected to (bus 1 requires special setup)",
            json_schema_extra={X_REQUIRED: True},
        )
        color_order: Annotated[str, OneOf(RGB_MAPPING), OutputSetting()] = Field(
            "RGB",
            description="Color order",
        )
        white_mode: Annotated[
            str, OneOf(WHITE_FUNCS_MAPPING.keys()), OutputSetting()
        ] = Field(
            "None",
            description="White channel handling mode, if RGB leave as None",
        )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "SPI_WS281X"

    @override
    async def _connect(self, attempt: OpenAttempt) -> SpiStripOutput:
        if not spidev_installed:
            raise OutputUnsupported(
                "the spidev module is not installed",
                told="The spidev package is not installed. Install it with 'pip install spidev'",
            )
        with self.device_lock:
            bus = self.config.spi_bus
            output_mode = OutputMode(self.config.color_order, self.config.white_mode)
        try:
            spi = await self._run_blocking(open_spi, bus, discard=close_spi)
        except OSError as error:
            raise OutputNotReady(
                f"SPI bus {bus} could not be opened: {error}",
                told="The SPI bus could not be opened. On a Raspberry Pi, turn SPI on with 'sudo raspi-config'",
            ) from error
        return SpiStripOutput(spi, output_mode)
