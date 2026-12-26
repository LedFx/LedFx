import logging
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LED_COUNT, Device
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import OpenAttempt

_LOGGER = logging.getLogger(__name__)


class NoOutput:
    """An output that throws its frames into the abyss."""

    def send(self, frame: NDArray[np.generic]) -> None:
        pass

    def close(self) -> None:
        pass


class DummyDevice(Device[NoOutput]):
    """Dummy device for browser render only"""

    NAME = "Dummy"
    SUMMARY = "No real lights: you see the effects on the screen only."
    NOT_TOLD = ("pixel_count",)
    # It sends nothing.
    SENDS_CAN_WAIT = False

    class Config(Device.Config):
        pixel_count: Annotated[int, LED_COUNT] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "Dummy"

    @override
    async def _connect(self, attempt: OpenAttempt) -> NoOutput:
        return NoOutput()
