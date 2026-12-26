import logging
from collections.abc import Callable
from typing import Annotated

import numpy as np
import serial
from ledfx_senders.encoders import encode_adalight
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, OneOf
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import COLOR_ORDER, LED_COUNT, SerialDevice
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import OutputLost

_LOGGER = logging.getLogger(__name__)

COLOR_ORDERS = [
    "RGB",
    "RBG",
    "GRB",
    "BRG",
    "GBR",
    "BGR",
]


class AdalightOutput:
    """An open serial port that frames are written to in the Adalight
    protocol, in the device's color order at the time of each frame: a
    new color order needs no reopen, which would reset an Arduino."""

    def __init__(self, port: serial.Serial, color_order: Callable[[], str]) -> None:
        self.port = port
        self.color_order = color_order

    def send(self, frame: NDArray[np.generic]) -> None:
        try:
            self.port.write(encode_adalight(frame, self.color_order()))
        except serial.SerialException as error:
            raise OutputLost(
                f"Serial connection interrupted ({error}). Please check "
                "connections and ensure your device is functioning correctly."
            ) from error

    def close(self) -> None:
        self.port.close()


class AdalightDevice(SerialDevice[AdalightOutput]):
    """Adalight device support"""

    NAME = "Adalight"
    SUMMARY = "An LED strip on an Arduino or a similar board, over USB."
    NOT_TOLD = ("pixel_count",)

    @property
    @override
    def stays_black(self) -> bool:
        # A WLED on a USB port takes Adalight too, and has its timeout there.
        return False

    class Config(SerialDevice.Config):
        pixel_count: Annotated[int, LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )
        # Not an output setting: AdalightOutput reads it for each frame.
        color_order: Annotated[
            str,
            OneOf(list(COLOR_ORDERS)),
            COLOR_ORDER,
        ] = Field(
            "RGB", description="Color order", json_schema_extra={X_REQUIRED: True}
        )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "Adalight"

    @override
    def _make_output(self, port: serial.Serial) -> AdalightOutput:
        return AdalightOutput(port, self._color_order)

    def _color_order(self) -> str:
        return self.config.color_order
