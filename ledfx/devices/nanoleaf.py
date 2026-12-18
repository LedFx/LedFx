import asyncio
import logging
import threading
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Annotated, Literal

import numpy as np
import requests
from ledfx_senders import NanoleafSender
from numpy.typing import NDArray
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema
from requests import ConnectTimeout, ReadTimeout
from typing_extensions import override

from ledfx.configuration.fields import X_OMIT_DEFAULT, X_REQUIRED, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice
from ledfx.devices.addresses import Host, address_text
from ledfx.devices.output_supervisor import OpenAttempt, OutputNotReady
from ledfx.loop_thread import call_on_loop

_LOGGER = logging.getLogger(__name__)
# Every HTTP call to the panel has a timeout: without one an unreachable
# device would hang its caller.
REQUEST_TIMEOUT_S = 5.0
# The shorter timeout of the requests made to start or feed the stream (a
# frame, the switch to streaming) and of the LED count lookup.
SHORT_REQUEST_TIMEOUT_S = 2.0
# Panel IDs one UDP datagram holds, by streaming protocol version.
MOST_PANELS = {1: 255, 2: 8188}

LightPanelModel = "NL22"
CanvasModel = "NL29"


def put_tcp_frame(url: str, anim_data: str) -> requests.Response:
    """Send one frame to the panel as a custom animation. Blocking: run it
    in the executor."""
    return requests.put(
        url + "/effects",
        json={
            "write": {
                "command": "display",
                "animType": "custom",
                "loop": True,
                "palette": [],
                "animData": anim_data,
            }
        },
        timeout=SHORT_REQUEST_TIMEOUT_S,
    )


def put_udp_command(url: str, version: int) -> requests.Response:
    """Tell the panel to take frames over UDP (external control). Blocking:
    run it in the executor."""
    return requests.put(
        url + "/effects",
        json={
            "write": {
                "command": "display",
                "animType": "extControl",
                "extControlVersion": f"v{version}",
            }
        },
        timeout=SHORT_REQUEST_TIMEOUT_S,
    )


def tcp_anim_data(panel_ids: tuple[int, ...], frame: NDArray[np.generic]) -> str:
    """A frame as the animData of a one-step custom animation: each panel's
    colour, in layout order."""
    colours = frame.astype(int).clip(0, 255)
    steps = [
        f" {panel_id} 1 {red} {green} {blue} 0 0"
        for panel_id, (red, green, blue) in zip(panel_ids, colours.tolist())
    ]
    return str(len(steps)) + "".join(steps)


@dataclass(frozen=True)
class TcpFrame:
    """A frame for a panel in TCP mode, as its animData."""

    anim_data: str
    # The black frame flushed as the device stops darkens the panel, so it
    # is still sent once the output has closed.
    is_black: bool


class NanoleafTcpOutput:
    """A panel in TCP mode. Each frame goes to the panel as a custom
    animation in an HTTP PUT, one PUT at a time, from the loop's executor
    (NanoleafDevice._send_tcp_frames). A frame sent while a PUT is in
    flight replaces any frame still waiting, so a slow panel never holds
    up rendering."""

    def __init__(
        self,
        url: str,
        panel_ids: tuple[int, ...],
        loop: asyncio.AbstractEventLoop,
        attempt: OpenAttempt,
    ) -> None:
        self.url = url
        self.panel_ids = panel_ids
        self._loop = loop
        # The open it was made for: stale once the config changes, though
        # the supervisor has not closed the output yet.
        self.attempt = attempt
        # Guards the waiting frame and closed: render threads send, the
        # loop takes frames and closes.
        self._lock = threading.Lock()
        self._waiting_frame: TcpFrame | None = None
        self._closed = False
        # Set on the loop when a frame waits or the output closes.
        self.wake = asyncio.Event()
        # The task that sends the frames, until the output closes.
        self.sending: asyncio.Task[None] | None = None

    def send(self, frame: NDArray[np.generic]) -> None:
        tcp_frame = TcpFrame(
            anim_data=tcp_anim_data(self.panel_ids, frame), is_black=not frame.any()
        )
        with self._lock:
            if self._closed:
                return
            self._waiting_frame = tcp_frame
        call_on_loop(self._loop, self.wake.set)

    def take_waiting_frame(self) -> TcpFrame | None:
        """The newest frame not yet sent, if any; it is no longer waiting.
        A lit frame is dropped once the output is out of date (a config
        change), even before the supervisor closes it: only the black
        frame that darkens the panel still goes."""
        with self._lock:
            tcp_frame = self._waiting_frame
            self._waiting_frame = None
        if tcp_frame is None or tcp_frame.is_black:
            return tcp_frame
        if not self.attempt.is_current():
            return None
        return tcp_frame

    def close(self) -> None:
        """Take no more frames. A waiting frame is dropped unless it is the
        black one that darkens the panel; it and a PUT in flight are still
        sent: NanoleafDevice._disconnect waits for them."""
        with self._lock:
            self._closed = True
            waiting = self._waiting_frame
            if waiting is not None and not waiting.is_black:
                self._waiting_frame = None
        call_on_loop(self._loop, self.wake.set)

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed


NanoleafOutput = NanoleafSender | NanoleafTcpOutput


class NanoleafDevice(NetworkedDevice[NanoleafOutput]):
    """
    Dedicated Nanoleaf device support
    This class fetches its config (px count, etc) from the Nanoleaf device
    at launch, and lets the user choose a sync mode to use.

    UDP mode streams through a NanoleafSender, once a PUT has switched the
    panel to external control. TCP mode sends each frame as an HTTP PUT
    (NanoleafTcpOutput). Switching modes closes the old output before the
    new one opens: the last TCP frame's PUT has ended before the UDP
    command is sent, so no TCP frame reaches a panel in UDP mode.
    """

    class Config(NetworkedDevice.Config):
        ip_address: Annotated[Host, OutputSetting()] = Field(
            description="Hostname or IP address of the device",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[int, OutputSetting()] = Field(16021, description="port")
        udp_port: Annotated[int, OutputSetting()] = Field(60222, description="port")
        auth_token: Annotated[str | None, OutputSetting()] = Field(
            None, description="Auth token", json_schema_extra={X_OMIT_DEFAULT: True}
        )
        sync_mode: Annotated[Literal["TCP", "UDP"], OutputSetting()] = Field(
            "UDP", description="Streaming protocol to Nanoleaf device"
        )
        # Read from the device at setup, not set by the user: left out of
        # the schema.
        model: Annotated[SkipJsonSchema[str | None], OutputSetting()] = Field(
            None, json_schema_extra={X_OMIT_DEFAULT: True}
        )
        pixel_layout: Annotated[
            SkipJsonSchema[list[dict[str, int]] | None], OutputSetting()
        ] = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
        pixel_count: Annotated[SkipJsonSchema[int], OutputSetting()] = Field(1, ge=1)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self._device_type = "Nanoleaf"

    @override
    def config_updated(self, config):
        super().config_updated(config)
        if not self._output_changed():
            return
        if self.config.model is not None and not self._panel_ids():
            # Setup has read the panels: no output can open without them,
            # so the running one is kept.
            raise ValueError(
                f"{self.name}: the Nanoleaf panel layout cannot be cleared"
            )
        if self.config.sync_mode == "UDP":
            self._check_panel_ids()

    def url(self, token: str | None, destination: IPv4Address | None = None) -> str:
        host = (
            self.config.ip_address if destination is None else address_text(destination)
        )
        return f"http://{host}:{self.config.port}/api/v1/{token}"

    def setup_subdevice(self):
        self.activate()

    def _panel_ids(self) -> tuple[int, ...]:
        # Empty until setup reads the layout from the device.
        pixel_layout = self.config.pixel_layout or []
        return tuple(panel["panelId"] for panel in pixel_layout)

    def _udp_version(self) -> int:
        return 1 if self.config.model == LightPanelModel else 2

    def _check_panel_ids(self) -> None:
        """Refuse a layout one UDP datagram can't carry: duplicate panel IDs,
        more panels than the protocol version holds, or a panel ID outside
        its range. Nothing to check before setup reads the layout."""
        panel_ids = self._panel_ids()
        if not panel_ids:
            return
        if len(set(panel_ids)) != len(panel_ids):
            raise ValueError(f"{self.name}: Nanoleaf panel IDs must be unique")
        version = self._udp_version()
        if len(panel_ids) > MOST_PANELS[version]:
            raise ValueError(f"{self.name}: too many Nanoleaf panels for UDP")
        highest_id = 255 if version == 1 else 65535
        for panel_id in panel_ids:
            if not 0 <= panel_id <= highest_id:
                raise ValueError(
                    f"{self.name}: Nanoleaf panel ID must be between 0 and {highest_id}"
                )

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> NanoleafOutput:
        with self.device_lock:
            sync_mode = self.config.sync_mode
            url = self.url(self.config.auth_token, destination)
            panel_ids = self._panel_ids()
            version = self._udp_version()
            udp_port = self.config.udp_port
        if sync_mode == "TCP":
            output = NanoleafTcpOutput(url, panel_ids, self._ledfx.loop, attempt)
            output.sending = self._ledfx.loop.create_task(self._send_tcp_frames(output))
            return output
        sender = NanoleafSender(
            destination=address_text(destination),
            port=udp_port,
            version=version,
            panel_ids=panel_ids,
        )
        try:
            # TODO(track A): the panel's HTTP API, moved to aiohttp.
            response = await self._run_blocking(put_udp_command, url, version)
        except requests.RequestException as error:
            sender.close()
            raise OutputNotReady(
                f"Nanoleaf did not answer the streaming command: {error}"
            ) from error
        if not 200 <= response.status_code < 300:
            sender.close()
            raise OutputNotReady(
                f"Nanoleaf rejected streaming activation: HTTP {response.status_code}"
            )
        return sender

    async def _send_tcp_frames(self, output: NanoleafTcpOutput) -> None:
        """Send output's newest frame, one PUT at a time, until it closes
        and no frame waits."""
        while True:
            tcp_frame = output.take_waiting_frame()
            if tcp_frame is None:
                if output.closed:
                    return
                await output.wake.wait()
                output.wake.clear()
                continue
            try:
                response = await self._run_blocking(
                    put_tcp_frame, output.url, tcp_frame.anim_data
                )
            except requests.Timeout as error:
                self._supervisor.report_lost(
                    output, f"WriteTCP failure, is the Nanoleaf powered? {error}"
                )
            except requests.RequestException as error:
                # Logged, and the next frame is still sent: the black frame
                # flushed as the device stops must darken the panel.
                _LOGGER.warning("%s WriteTCP failure: %s", self.name, error)
            else:
                if response.status_code == 400:
                    self._supervisor.report_lost(
                        output, "Nanoleaf answered Bad Request"
                    )

    @override
    async def _disconnect(self, output: NanoleafOutput) -> None:
        output.close()
        if isinstance(output, NanoleafTcpOutput) and output.sending is not None:
            # Wait for the PUT in flight, so no TCP frame reaches the panel
            # after whatever opens next (the UDP streaming command).
            await asyncio.gather(output.sending, return_exceptions=True)

    def get_token(self):
        _LOGGER.info("acquiring nanoleaf auth token...")
        response = requests.post(self.url("new"), timeout=REQUEST_TIMEOUT_S)

        if response and response.status_code == 200:
            data = response.json()
            if "auth_token" in data:
                return data["auth_token"]

        raise Exception("No token, press sync button first")  # noqa: TRY002

    def _check_target(self, target: tuple[str, int], what: str) -> None:
        """Refuse a result fetched from an address the device no longer has.

        The requests run off the event loop, so the device's config can
        change while one is in flight.
        """
        if (self.config.ip_address, self.config.port) != target:
            raise ValueError(
                f"{self.name}: the address changed while fetching {what}; try again"
            )

    async def async_initialize(self):
        await super().async_initialize()

        auth_token = self.config.auth_token
        target = (self.config.ip_address, self.config.port)

        if not auth_token:
            # Blocking HTTP: keep it off the event loop.
            auth_token = await asyncio.to_thread(self.get_token)
            self._check_target(target, "the auth token")
            self.update_config({"auth_token": auth_token})

        _LOGGER.info("fetching nanoleaf's device info...")

        try:
            nanoleaf_config = (
                await asyncio.to_thread(
                    requests.get,
                    self.url(self.config.auth_token),
                    timeout=REQUEST_TIMEOUT_S,
                )
            ).json()
        except (ConnectTimeout, ReadTimeout) as e:
            raise ValueError(f"{self.name} could not fetch Nanoleaf info: {e}") from e
        self._check_target(target, "the device info")

        _LOGGER.debug("nanoleaf config response: %s", nanoleaf_config)

        if "panelLayout" in nanoleaf_config:
            _LOGGER.info("parsing panel layout...")
            panels = [
                {"x": i["x"], "y": i["y"], "panelId": i["panelId"]}
                for i in sorted(
                    nanoleaf_config["panelLayout"]["layout"]["positionData"],
                    key=lambda panel: (panel["x"], panel["y"]),
                )
                if i["panelId"] != 0
            ]
        else:
            # Nanoleaf Matter WiFi Essentials devices (Holiday String Lights,
            # Essentials Lightstrips, Rope Lights, Floor Lamp, WiFi A19, etc.)
            # do not expose panelLayout. Fall back to the /length endpoint
            # to determine pixel count, and address LEDs by simple index.
            _LOGGER.info("no panelLayout found, falling back to /length endpoint...")
            try:
                length_response = (
                    await asyncio.to_thread(
                        requests.get,
                        self.url(self.config.auth_token) + "/length",
                        timeout=SHORT_REQUEST_TIMEOUT_S,
                    )
                ).json()
            except (ConnectTimeout, ReadTimeout) as e:
                raise ValueError(
                    f"{self.name} could not fetch Nanoleaf LED length: {e}"
                ) from e
            self._check_target(target, "the LED count")
            num_leds = length_response["numLEDs"]
            panels = [{"x": i, "y": 0, "panelId": i} for i in range(num_leds)]

        config = {
            "name": self.config.name,
            "pixel_count": len(panels),
            "pixel_layout": panels,
            "refresh_rate": 30,  # problems with too fast udp packets
            "model": nanoleaf_config["model"],
        }

        if nanoleaf_config["model"] == LightPanelModel:
            config["udp_port"] = 60221

        self.update_config(config)

        self.setup_subdevice()
