import logging
from ipaddress import IPv4Address
from typing import Annotated

import flux_led
import numpy as np
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import X_REQUIRED, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice
from ledfx.devices.context import DeviceContext
from ledfx.devices.output_supervisor import OpenAttempt, OutputLost, OutputNotReady
from ledfx.zengge_discovery import ZENGGE_FINDER

_LOGGER = logging.getLogger(__name__)

# Seconds a frame may wait for the bulb to take it: a bulb without power takes
# no more once the socket's buffer is full, and a send holds the device's lock.
SEND_TIMEOUT_S = 0.5


class ZenggeOutput:
    """A connected bulb, turned on: each frame sets it to the colour of
    the frame's first pixel. Closing it turns the bulb off."""

    def __init__(self, bulb: flux_led.WifiLedBulb, address: str) -> None:
        self.bulb = bulb
        self.address = address

    def send(self, frame: NDArray[np.generic]) -> None:
        """Set the bulb to the frame's first pixel. Raises OutputLost if
        the connection failed: the supervisor reconnects with backoff. A colour the library rejects
        drops that frame only."""
        first_pixel = frame[0].astype(np.dtype("B"))
        red, green, blue = first_pixel.tolist()
        try:
            # persist: whether the bulb stores the colour, to show it again
            # after a power cut. Not for one of many frames a second.
            # retry: not tried again here, the supervisor reconnects.
            self.bulb.setRgb(red, green, blue, persist=False, retry=0)
        except OSError as error:
            raise OutputLost(f"the bulb stopped answering: {error}") from error
        except ValueError as error:
            _LOGGER.debug("The bulb rejected a frame: %s", error)

    def close(self) -> None:
        """Turn the bulb off and disconnect. Blocking: run it in the
        executor."""
        try:
            self.bulb.turnOff()
        finally:
            self.let_go()

    def let_go(self) -> None:
        """Disconnect, and leave the bulb as it is."""
        self.bulb.close()


def connect_to_bulb(destination: str) -> ZenggeOutput:
    """Turn the bulb on and connect to it. Raises OutputNotReady if it
    cannot be reached, and closes a bulb that does not turn on. Blocking:
    run it in the executor."""
    try:
        bulb = flux_led.WifiLedBulb(destination)
    except OSError as error:
        raise OutputNotReady(f"cannot reach the bulb: {error}") from error
    try:
        bulb.turnOn()
        # turnOn disconnects. Connect again here: otherwise the first frame
        # would, on the render thread, which holds the device's lock. The
        # event loop takes that lock too, and a connect to a bulb that has
        # gone takes 15 s to give up.
        bulb.connect()
        if bulb._socket is not None:
            bulb._socket.settimeout(SEND_TIMEOUT_S)
    except OSError as error:
        bulb.close()
        raise OutputNotReady(f"the bulb did not turn on: {error}") from error
    except BaseException:
        bulb.close()
        raise
    return ZenggeOutput(bulb, destination)


class ZenggeDevice(NetworkedDevice[ZenggeOutput]):
    """Zengge/MagicHome/FluxLED device support"""

    NAME = "Zengge / MagicHome"
    SUMMARY = "Wi-Fi bulbs and LED controllers of the MagicHome app."
    FINDER = ZENGGE_FINDER
    # A TCP send waits for the bulb.
    SENDS_CAN_WAIT = True

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[
            int,
            InForms(
                title="Number of LEDs",
                help="1 is enough: the whole bulb shows one color.",
            ),
        ] = Field(
            1,
            description="Number of individual pixels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # Closing turns it off.
        return False

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "Zengge/MagicHome/FluxLED"

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> ZenggeOutput:
        """Connect to the bulb in the executor. Break-before-make: the
        supervisor turns the old connection's bulb off first."""
        try:
            output = await self._run_blocking(
                connect_to_bulb, str(destination), discard=ZenggeOutput.close
            )
        except OutputNotReady:
            self._note_contact(destination, "no_answer")
            raise
        # One that is reached but doesn't tell its state takes frames all the same.
        self._note_contact(
            destination, "answered" if output.bulb.available else "no_answer"
        )
        return output

    @override
    async def _disconnect(self, output: ZenggeOutput) -> None:
        has_left = self._has_left(output.address)
        try:
            await self._run_blocking(output.let_go if has_left else output.close)
        except OSError as error:
            _LOGGER.warning("%s was not turned off: %s", self.name, error)
