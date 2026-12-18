import asyncio
import logging
import socket
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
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
from ledfx.devices import LegacyNetworkedDevice, NetworkedDevice
from ledfx.devices.addresses import Host, address_text, look_up
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.loop_thread import GenerationTicket, apply_if_current, call_on_loop

_LOGGER = logging.getLogger(__name__)
# Every HTTP call to the panel has a timeout: without one an unreachable
# device would hang its caller.
REQUEST_TIMEOUT_S = 5.0
# The shorter timeout of the requests made to start or feed the stream (a
# frame, the switch to streaming) and of the LED count lookup.
SHORT_REQUEST_TIMEOUT_S = 2.0

LightPanelModel = "NL22"
CanvasModel = "NL29"


@dataclass
class TcpFrame:
    """A frame for a panel in TCP mode, the device URL it goes to, and the
    output session it was flushed in."""

    url: str
    anim_data: str
    session: GenerationTicket
    is_black: bool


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


class NanoleafDevice(LegacyNetworkedDevice):
    """
    Dedicated Nanoleaf device support
    This class fetches its config (px count, etc) from the Nanoleaf device
    at launch, and lets the user choose a sync mode to use.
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

    status: dict[int, tuple[int, int, int]]
    _sender: NanoleafSender | None = None

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self._device_type = "Nanoleaf"
        self.status = {}
        self._generation = 0
        # TCP mode: the newest frame not yet sent, and whether the loop is
        # sending frames (one PUT at a time). Both guarded by device_lock.
        self._newest_tcp_frame: TcpFrame | None = None
        self._sending_tcp_frames = False
        self._tcp_sender_task: asyncio.Task[None] | None = None

    def config_updated(self, config):
        super().config_updated(config)
        with self.device_lock:
            if self._output_changed():
                self._replace_output()
                super().activate()

    def url(self, token: str | None, destination: IPv4Address | None = None) -> str:
        host = (
            self.config.ip_address if destination is None else address_text(destination)
        )
        return f"http://{host}:{self.config.port}/api/v1/{token}"

    @override
    async def resolve_address(
        self, success_callback: Callable[[], object] | None = None
    ) -> None:
        with self.device_lock:
            address, generation = self.config.ip_address, self._generation
        try:
            destination = await look_up(address, self._ledfx.thread_executor)
        except OutputNotReady as error:
            with self.device_lock:
                if generation == self._generation and address == self.config.ip_address:
                    self._online = False
                    _LOGGER.warning("Device %s: %s", self.name, error)
            return
        with self.device_lock:
            if generation != self._generation or address != self.config.ip_address:
                return
            if self._sender is not None or self._active:
                # Preparing the UDP/REST session may fail. Publish destination
                # and online state only after the replacement succeeds.
                self._replace_output(destination)
            self._destination = destination
            self._online = True
        if success_callback is not None:
            success_callback()

    def setup_subdevice(self):
        self.activate()

    def _replace_output(self, destination: IPv4Address | None = None) -> None:
        if destination is None:
            # Blocking, on the loop: track A moves it off.
            destination = IPv4Address(socket.gethostbyname(self.config.ip_address))
        candidate = None
        if self.config.sync_mode == "UDP":
            version = 1 if self.config.model == LightPanelModel else 2
            # Empty until setup reads the layout from the device.
            pixel_layout = self.config.pixel_layout or []
            panel_ids = tuple(panel["panelId"] for panel in pixel_layout)
            candidate = NanoleafSender(
                destination=address_text(destination),
                port=self.config.udp_port,
                version=version,
                panel_ids=panel_ids,
            )
            try:
                response = requests.put(
                    self.url(self.config.auth_token, destination) + "/effects",
                    json={
                        "write": {
                            "command": "display",
                            "animType": "extControl",
                            "extControlVersion": f"v{version}",
                        }
                    },
                    timeout=SHORT_REQUEST_TIMEOUT_S,
                )
                if not 200 <= response.status_code < 300:
                    raise OSError(
                        f"Nanoleaf rejected streaming activation: HTTP {response.status_code}"
                    )
            except Exception:
                candidate.close()
                raise
        old = self._sender
        self._sender = candidate
        self._destination = destination
        self._generation += 1
        # A TCP frame flushed for the old output is not sent.
        self._output_generation.next()
        self.status = {}
        if old is not None:
            old.close()

    def activate(self):
        with self.device_lock:
            try:
                self._replace_output()
            except (ConnectTimeout, ReadTimeout, OSError) as error:
                _LOGGER.warning("%s activate failure: %s", self.name, error)
                if self._sender is None:
                    self.set_offline()
                return
            super().activate()

    def deactivate(self):
        with self.device_lock:
            self._generation += 1
            self._output_generation.next()
            if self._sender is not None:
                self._sender.close()
                self._sender = None
            super().deactivate()

    def write_udp(self, data: NDArray[np.generic]) -> None:
        if self._sender is not None:
            self._sender.send(data)

    def _tcp_anim_data(self) -> str:
        """The digital twin (status) as the panel's animData."""
        anim_data = str(len(self.status))
        for key, (r, g, b) in self.status.items():
            anim_data += f" {key!s} 1 {r} {g} {b} 0 0"
        return anim_data

    def _queue_tcp_frame(self, tcp_frame: TcpFrame) -> None:
        """Keep the newest frame for the loop to send, and start the loop
        sending if it isn't already. The caller (the render thread's flush)
        holds device_lock, and never waits on the network."""
        self._newest_tcp_frame = tcp_frame
        if self._sending_tcp_frames:
            return  # the running sender takes this frame next
        self._sending_tcp_frames = True
        call_on_loop(self._ledfx.loop, self._start_tcp_sender)

    def _start_tcp_sender(self) -> None:
        """Loop only."""
        self._tcp_sender_task = self._ledfx.loop.create_task(self._send_tcp_frames())
        self._tcp_sender_task.add_done_callback(self._tcp_sender_done)

    def _take_newest_tcp_frame(self) -> TcpFrame | None:
        """The newest frame worth sending, or None when none waits. Then
        the sender stops, under the same lock the render thread holds when
        it checks whether a sender is running."""
        with self.device_lock:
            tcp_frame = self._newest_tcp_frame
            self._newest_tcp_frame = None
            if tcp_frame is not None and self._should_send(tcp_frame):
                return tcp_frame
            self._sending_tcp_frames = False
            return None

    def _should_send(self, tcp_frame: TcpFrame) -> bool:
        """A frame of the current output session is sent. Once the device
        has stopped, its last frame is still sent if it is black: that is
        the frame that darkens the panel on deactivation. Any other frame
        from an earlier session, or for an earlier address or mode, is
        dropped. The caller holds device_lock."""
        if tcp_frame.session.is_current():
            return True
        return tcp_frame.is_black and not self.is_active()

    async def _send_tcp_frames(self) -> None:
        """Send the newest frame, one PUT at a time, until none waits.
        Frames flushed while a PUT is in flight replace each other."""
        try:
            while True:
                tcp_frame = self._take_newest_tcp_frame()
                if tcp_frame is None:
                    return
                # The reply, or the failure, of a frame from an earlier
                # session is dropped: it says nothing about the current one.
                await apply_if_current(
                    self._ledfx.loop.run_in_executor(
                        self._ledfx.thread_executor,
                        partial(put_tcp_frame, tcp_frame.url, tcp_frame.anim_data),
                    ),
                    lock=self.device_lock,
                    is_current=tcp_frame.session.is_current,
                    apply=self._check_tcp_reply,
                    failure=requests.RequestException,
                    on_failure=self._tcp_frame_failed,
                )
        except BaseException:
            # Let the next flush start a new sender.
            with self.device_lock:
                self._sending_tcp_frames = False
            raise

    def _check_tcp_reply(self, response: requests.Response) -> None:
        """The caller holds device_lock."""
        if response.status_code == 400:
            _LOGGER.warning("%s Bad Request Response", self.name)
            self.set_offline()

    def _tcp_frame_failed(self, error: requests.RequestException) -> None:
        """A timeout takes the device offline. Any other request error is
        logged, and the sender goes on to the next frame, so the black
        frame flushed before a stop is still sent. The caller holds
        device_lock."""
        if isinstance(error, requests.Timeout):
            _LOGGER.warning(
                "%s WriteTCP failure, Is Nanoleaf powered? %s", self.name, error
            )
            self.set_offline()
        else:
            _LOGGER.warning("%s WriteTCP failure: %s", self.name, error)

    def _tcp_sender_done(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            _LOGGER.warning("%s WriteTCP failure: %s", self.name, error)

    @override
    async def _drain(self) -> None:
        """Send the last frame, the black one the virtuals flushed at
        shutdown, before the core stops the executor."""
        # Let a sender queued by that flush start.
        await asyncio.sleep(0)
        sender = self._tcp_sender_task
        if sender is not None:
            await asyncio.gather(sender, return_exceptions=True)

    def flush(self, data):
        with self.device_lock:
            if self.config.sync_mode == "UDP":
                self.write_udp(data)
                return
            # Empty until setup reads the layout from the device.
            pixel_layout = self.config.pixel_layout or []
            for panel, col in zip(pixel_layout, data.astype(int).clip(0, 255)):
                self.status[panel["panelId"]] = col.tolist()
            if self.config.sync_mode == "TCP":
                tcp_frame = TcpFrame(
                    url=self.url(self.config.auth_token),
                    anim_data=self._tcp_anim_data(),
                    session=self._output_generation.current(),
                    is_black=not data.any(),
                )
                self._queue_tcp_frame(tcp_frame)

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
