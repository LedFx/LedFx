import io
import logging
import socket
import time
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Annotated

import aiohttp
import numpy as np
import requests
import xled
from ledfx_senders.encoders import RGBGather
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter
from requests import PreparedRequest, Response
from requests.adapters import HTTPAdapter
from typing_extensions import TypedDict, override
from xled.auth import AUTH_HEADER_NAME

from ledfx.configuration.fields import X_REQUIRED, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import MatrixShape, NetworkedDevice, Preparation
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.devices.session_watch import SessionAnswer, SessionWatch
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.messages import Message
from ledfx.twinkly_discovery import TWINKLY_SQUARES_FINDER

_LOGGER = logging.getLogger(__name__)
# LEDs in one 8x8 panel.
PANEL_LEDS = 64
# Seconds a request to the device may take to connect, and then to wait
# for its reply.
REQUEST_TIMEOUT_S = (3.0, 5.0)
# The device's UDP port for real-time frames.
FRAME_PORT = 7777
# Seconds the device has to answer whether it still streams.
QUESTION_TIMEOUT_S = 2.0
# How much shorter than LedFx had it open a device's uptime can be without a
# restart: in seconds, as clocks move in steps (of 16 ms on Windows with
# Python 3.11), and as a share, as no two run at the same speed.
UPTIME_SLACK_S = 0.1
UPTIME_SLACK_SHARE = 0.001


# What a question to Squares raises when they do not answer.
NO_SQUARES_ANSWERED = (requests.ConnectionError, requests.Timeout)


class ModeReply(TypedDict):
    """The part of the reply to led/mode that is read."""

    mode: str


class UptimeReply(TypedDict):
    """The part of the reply to gestalt that is read again."""

    # Milliseconds, in the firmware that takes LedFx's frames (version 3).
    uptime: float


MODE_REPLY = TypeAdapter(ModeReply)
UPTIME_REPLY = TypeAdapter(UptimeReply)


class TimedAdapter(HTTPAdapter):
    """Sends xled's requests, its login ones included, with
    REQUEST_TIMEOUT_S: xled gives none a timeout, so a controller that
    never answers would hang the call for good."""

    @override
    def send(
        self,
        request: PreparedRequest,
        stream: bool = False,
        timeout: float | tuple[float | None, float | None] | None = None,
        verify: bool | str = True,
        cert: str | tuple[str, str] | None = None,
        proxies: dict[str, str] | None = None,
    ) -> Response:
        if timeout is None:
            timeout = REQUEST_TIMEOUT_S
        return super().send(request, stream, timeout, verify, cert, proxies)


class FrameSocket:
    """The UDP socket one device's frames go through, from a port that the
    system picks. xled's own (UDPClient) takes port 7777 on this machine as
    well, so only one device at a time could stream."""

    def __init__(self, destination: str) -> None:
        self.destination = destination
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(self, message: bytes | bytearray) -> int:
        return self._socket.sendto(message, (self.destination, FRAME_PORT))

    def close(self) -> None:
        self._socket.close()


class TwinklyController(xled.HighControlInterface):
    """A device's HTTP API, which sends its frames through a FrameSocket."""

    def __init__(self, destination: str) -> None:
        super().__init__(destination)
        self._frame_socket: FrameSocket | None = None

    @property
    @override
    def udpclient(self) -> FrameSocket:
        if self._frame_socket is None:
            self._frame_socket = FrameSocket(self.host)
        return self._frame_socket


def controller(destination: str) -> TwinklyController:
    """The HTTP API of the device at destination. Every request made
    through it can time out, raising requests.Timeout, or
    requests.ConnectionError if the answer stops halfway: both OSErrors."""
    ctrl = TwinklyController(destination)
    ctrl.session.mount("http://", TimedAdapter())
    return ctrl


def set_mode(ctrl: xled.HighControlInterface, mode: str) -> None:
    """Set the device's mode. Blocking HTTP. Raises an OSError if the
    device refuses, which it says in the reply of a request that itself
    succeeds (HTTP 200)."""
    ctrl.set_mode(mode).raise_for_status()


@dataclass(frozen=True)
class TwinklyLayout:
    """What the device reported: its LED coordinates, as a grid."""

    pixel_count: int
    width: int
    height: int
    # Where each LED's colour is in a row-major frame.
    gather: RGBGather


class TwinklyOutput:
    """A device in real-time mode: each frame goes to its LEDs in the
    order of its reported layout."""

    def __init__(self, ctrl: xled.HighControlInterface, gather: RGBGather) -> None:
        self.ctrl = ctrl
        self.gather = gather
        # Whether a frame was sent: the first opens the controller's
        # FrameSocket.
        self.frames_started = False

    def send(self, frame: NDArray[np.generic]) -> None:
        encoded = self.gather.encode(frame)
        self.frames_started = True
        # the xled lib supports large packets with version 3, but not persistent sockets
        self.ctrl.set_rt_frame_socket(io.BytesIO(encoded), version=3)

    def close(self) -> None:
        """Back to the device's own effects, and close the frames' UDP
        socket even if the device does not answer. Blocking HTTP: run it in
        the executor."""
        try:
            leave_real_time(self.ctrl)
        finally:
            self.let_go()

    def let_go(self) -> None:
        """Close the frames' UDP socket, and leave the device as it is."""
        if self.frames_started:
            self.ctrl.udpclient.close()


def read_led_coordinates(destination: str) -> NDArray[np.float32]:
    """The device's LED coordinates, in its own order. Blocking HTTP: run
    it in the executor."""
    ctrl = controller(destination)
    info = ctrl.get_device_info()
    _LOGGER.debug("Twinkly Squares device info: %s", info.data)
    coordinates = ctrl.get_led_layout()["coordinates"]
    if len(coordinates) != info["number_of_led"]:
        _LOGGER.warning(
            "Twinkly reports %s LEDs but a layout of %s",
            info["number_of_led"],
            len(coordinates),
        )
    return np.array([[led["x"], led["y"]] for led in coordinates], dtype=np.float32)


def start_real_time(destination: str) -> xled.HighControlInterface:
    """Switch the device on, to full brightness, in real-time mode.
    Blocking HTTP: run it in the executor."""
    ctrl = controller(destination)
    # Its reply is not checked: it sets the mode "movie", which a device
    # with no movie may refuse, and real-time mode is what is wanted.
    ctrl.turn_on()
    ctrl.set_brightness(100)
    set_mode(ctrl, "rt")
    return ctrl


def leave_real_time(ctrl: xled.HighControlInterface) -> None:
    """Back to the device's own effects. Blocking HTTP: run it in the
    executor. Raises an OSError if the device refuses."""
    set_mode(ctrl, "movie")


async def ask_for_real_time(
    ctrl: xled.HighControlInterface, started_at: float
) -> SessionAnswer:
    """Ask the device whether it is still in real-time mode, for the token
    the frames are sent with. started_at is time.monotonic() from before
    ctrl started that mode.

    The requests are not ctrl's: it would log in again when the token has
    ended, which ends another app's, and have none for the frames
    meanwhile."""
    token = {AUTH_HEADER_NAME: str(ctrl.session.access_token)}
    timeout = aiohttp.ClientTimeout(total=QUESTION_TIMEOUT_S)
    # Read before the device reads its uptime: a slow answer would look like
    # a restart otherwise.
    open_for_s = time.monotonic() - started_at
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                f"{ctrl.base_url}led/mode", headers=token, allow_redirects=False
            ) as reply:
                status = reply.status
                if status >= 500:
                    return SessionAnswer.NO_ANSWER  # busy, or still starting
                mode = None
                if status != 401:  # the token has ended
                    mode = MODE_REPLY.validate_json(await reply.read())["mode"]
            if mode == "rt":
                return SessionAnswer.STREAMS
            # Needs no token.
            async with session.get(
                f"{ctrl.base_url}gestalt", allow_redirects=False
            ) as reply:
                gestalt = UPTIME_REPLY.validate_json(await reply.read())
    except (aiohttp.ClientError, TimeoutError):
        return SessionAnswer.NO_ANSWER
    except ValueError:
        return SessionAnswer.UNCLEAR
    slack_s = UPTIME_SLACK_S + UPTIME_SLACK_SHARE * open_for_s
    if gestalt["uptime"] / 1000 < open_for_s - slack_s:
        return SessionAnswer.FORGOT  # it has restarted
    if status == 401 and ctrl.session.client.token_expired:
        return SessionAnswer.FORGOT
    if status == 401 or mode == "off":
        # Another app logged in, or turned it off.
        return SessionAnswer.GIVEN_AWAY
    return SessionAnswer.STOPPED


class TwinklySquaresDevice(NetworkedDevice[ConnectionlessOutput[TwinklyOutput]]):
    """Twinkly Squares device support. Its layout is read from the device
    before each connect (_prepare_at), and gives the pixel count.
    Frames go over UDP: a send that fails shows the device offline, and
    the output keeps sending (ConnectionlessOutput). A device that
    restarted, or left real-time mode for want of frames, is started again
    (SessionWatch)."""

    NAME = "Twinkly Squares"
    SUMMARY = "Twinkly Squares panels."
    FINDER = TWINKLY_SQUARES_FINDER
    # A UDP send never waits.
    SENDS_CAN_WAIT = False

    class Config(NetworkedDevice.Config):
        panel_count: Annotated[
            int,
            InForms(
                title="Number of panels",
                help="How many Twinkly Squares hang together, each with 8 by 8 LEDs.",
            ),
        ] = Field(
            1,
            description="Number of 8x8 Twinkly Squares panels",
            ge=1,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # Closing sets the mode "movie", its own effects, also if it was off before:
        # LedFx doesn't ask.
        return False

    @property
    @override
    def stays_black(self) -> bool:
        # Closing brings its own effects back, as above.
        return False

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self._device_type = "TwinklySquares"
        # What the device reported, once it has been probed, and the address
        # it answered at.
        self._layout: TwinklyLayout | None = None
        self._layout_read_at: IPv4Address | None = None
        # Watches the device of the output, while there is one; loop only.
        self._watch: SessionWatch | None = None
        self.matrix_width = 0
        self.matrix_height = 0
        self._set_config_values(pixel_count=self._expected_pixel_count())

    @property
    @override
    def matrix_shape(self) -> MatrixShape | None:
        """The grid of squares the device reported, once probed, and while it
        is at the address it was probed at."""
        with self.device_lock:
            layout = self._layout
            read_here = self._layout_read_at == self.destination
        if layout is None or not read_here:
            return None
        return MatrixShape(rows=layout.height, columns=layout.width)

    def _expected_pixel_count(self) -> int:
        """The LED count the device reported, or 64 a panel until then."""
        if self._layout is not None:
            return self._layout.pixel_count
        return PANEL_LEDS * self.config.panel_count

    def config_updated(self, config):
        super().config_updated(config)
        self._set_config_values(pixel_count=self._expected_pixel_count())

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Read the LED layout, and store the pixel count it gives."""
        try:
            with self._asking(destination, no_answer=NO_SQUARES_ANSWERED):
                coordinates = await self._run_blocking(
                    read_led_coordinates, str(destination)
                )
        except (OSError, ValueError, KeyError) as error:
            raise OutputNotReady(f"could not read its layout: {error}") from error
        layout = self._layout_from(coordinates)
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("the config changed while probing")
            old_pixel_count = self.pixel_count
            old_layout = self._layout
            self._layout = layout
            self._layout_read_at = destination
            self.matrix_width = layout.width
            self.matrix_height = layout.height
            self._set_config_values(pixel_count=self._expected_pixel_count())
        # Outside the device locks, as update_config fires it: a new LED
        # count has the VirtualManager fit the virtuals on this device.
        if self.pixel_count != old_pixel_count:
            self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))
        if old_layout is not None and old_layout.height == layout.height:
            # Read again, and the same: rows the user set since are kept.
            return
        # The VirtualManager gives the grid's rows to the device's own
        # virtual and saves them.
        self._context.events.fire_event(
            DeviceGeometryChangedEvent(self.id, rows=layout.height)
        )

    def _layout_from(self, coords_xy: NDArray[np.float32]) -> TwinklyLayout:
        # Calculate actual grid dimensions from coordinate distribution
        x01_temp = (coords_xy[:, 0] + 1.0) * 0.5
        y01_temp = (coords_xy[:, 1] + 1.0) * 0.5
        width = len(np.unique(np.round(x01_temp * 1000)))
        height = len(np.unique(np.round(y01_temp * 1000)))
        _LOGGER.info("Twinkly grid: %sx%s = %s LEDs", width, height, width * height)
        try:
            perm = self.build_twinkly_perm(coords_xy, width, height, flip_y=True)
        except ValueError as error:
            # Probing again finds the same layout: wait for a config change.
            raise OutputUnsupported(
                str(error),
                told=Message(
                    "twinkly_layout_not_usable",
                    "LedFx can't use the LED layout that the Twinkly reports.",
                ),
            ) from error
        gather = RGBGather(tuple(int(index) for index in perm))
        return TwinklyLayout(len(coords_xy), width, height, gather)

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> ConnectionlessOutput[TwinklyOutput]:
        with self.device_lock:
            layout = self._layout
            # Used for this connect only: panels may be added or moved
            # before the next one, which reads the layout again.
            self._prepare_again()
        if layout is None:
            raise OutputNotReady("its layout has not been read")
        started_at = time.monotonic()
        try:
            with self._asking(destination, no_answer=NO_SQUARES_ANSWERED):
                ctrl = await self._run_blocking(
                    start_real_time, str(destination), discard=leave_real_time
                )
        except (OSError, ValueError) as error:
            raise OutputNotReady(f"could not start real-time mode: {error}") from error
        output = ConnectionlessOutput(
            TwinklyOutput(ctrl, layout.gather), self._supervisor, self.name
        )
        self._watch = SessionWatch(
            self._context.loop,
            self.name,
            ask=lambda: ask_for_real_time(ctrl, started_at),
            frames_sent=lambda: output.frames_sent,
            report_forgotten=lambda: self._supervisor.report_lost(
                output,
                "the Twinkly left real-time mode",
                told=Message(
                    "twinkly_stopped_streaming",
                    "The Twinkly stopped showing LedFx's colors.",
                ),
            ),
            unanswered_when_away=2,
            sends_fail=lambda: output.failing,
        )
        return output

    @override
    async def _disconnect(self, output: ConnectionlessOutput[TwinklyOutput]) -> None:
        if self._watch is not None:
            await self._watch.stop()
            self._watch = None
        if self._has_left(output.sender.ctrl.host):
            output.sender.let_go()
            return
        try:
            await self._run_blocking(output.close)
        except (OSError, ValueError) as error:
            _LOGGER.warning(
                "Twinkly %s did not leave real-time mode: %s", self.name, error
            )

    def build_twinkly_perm(self, coords_xy, width, height, flip_y=True):
        N = coords_xy.shape[0]

        # Find actual min/max of coordinates (don't assume -1 to 1)
        x_min, x_max = coords_xy[:, 0].min(), coords_xy[:, 0].max()
        y_min, y_max = coords_xy[:, 1].min(), coords_xy[:, 1].max()

        # Normalize to [0,1] based on actual range
        x01 = (coords_xy[:, 0] - x_min) / (x_max - x_min)
        y01 = (coords_xy[:, 1] - y_min) / (y_max - y_min)

        if flip_y:
            y01 = 1.0 - y01

        # Determine row,column integer positions
        cols = np.clip(np.rint(x01 * (width - 1)).astype(np.int32), 0, width - 1)
        rows = np.clip(np.rint(y01 * (height - 1)).astype(np.int32), 0, height - 1)

        # Row-major linear index (matching your incoming frame order)
        raster_idx = rows * width + cols

        # Sanity check: unique mapping
        unique_indices = np.unique(raster_idx)
        if unique_indices.size != N:
            from collections import Counter

            counts = Counter(raster_idx)
            collisions = {idx: count for idx, count in counts.items() if count > 1}
            _LOGGER.warning(
                "LED layout collision: %s duplicates found", len(collisions)
            )
            raise ValueError("LED layout collision – need resolution adjustment")

        return raster_idx.astype(np.int64)
