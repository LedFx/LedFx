import asyncio
import logging
import threading
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Annotated, Literal, NotRequired, TypeVar

import aiohttp
import numpy as np
from led_protocols import NanoleafSender
from led_protocols.encoders import encode_nanoleaf_anim_data
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter, ValidationError
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import TypedDict, override

from ledfx.configuration.fields import (
    X_OMIT_DEFAULT,
    InForms,
    OutputSetting,
    Secret,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import NetworkedDevice, NotPaired, OddReply
from ledfx.devices.addresses import address_text
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import OpenAttempt, OutputNotReady
from ledfx.devices.session_watch import SessionAnswer, SessionWatch
from ledfx.errors import RefusedConfig
from ledfx.loop_thread import call_on_loop
from ledfx.messages import BadValue, Message, Sentence, Told
from ledfx.nanoleaf_discovery import NANOLEAF_FINDER

_LOGGER = logging.getLogger(__name__)
# Every HTTP call to the panel has a timeout: without one an unreachable
# device would hang its caller.
REQUEST_TIMEOUT_S = 5.0
# The shorter timeout of the requests made to start or feed the stream (a
# frame, the switch to streaming) and of the LED count lookup.
SHORT_REQUEST_TIMEOUT_S = 2.0
# What a request to the panel raises when none answers: also when something else
# does.
NO_NANOLEAF_ANSWERED = (aiohttp.ClientError, TimeoutError, OddReply)
# The HTTP statuses of a refused frame that the next frame will get too: a
# bad request, a revoked token, an unknown URL. So does any redirect, as
# none is followed.
LASTING_REFUSALS = {400, 401, 403, 404}
# Refused frames in a row, with any other status, that mean the panel is
# lost: a busy panel refuses one now and then.
MOST_REFUSED_IN_A_ROW = 3
# The effect a panel names while it takes frames over UDP.
EXTERNAL_CONTROL = "*ExtControl*"
# Panel IDs one UDP datagram holds, by streaming protocol version.
MOST_PANELS = {1: 255, 2: 8188}

LightPanelModel = "NL22"

NOT_A_NANOLEAF = Sentence(
    "nanoleaf_not_at_address", "There is no Nanoleaf at {address}."
)
NANOLEAF_BUTTON_NOT_PRESSED = Message(
    "nanoleaf_button_not_pressed",
    "The Nanoleaf hasn't let LedFx in yet. Hold its power button for 5 to 7 seconds, "
    "until its lights flash, then try again. For a Skylight, choose Connect to API in "
    "the device's settings in the Nanoleaf app.",
)
LAYOUT_NOT_USABLE = Message(
    "nanoleaf_layout_not_usable",
    "LedFx can't use the panel layout that the Nanoleaf reports.",
)


class ServerErrorReply(OddReply):
    """An HTTP 5xx: what is there runs, but can't answer now."""


class TokenReply(TypedDict):
    auth_token: str


class PanelPosition(TypedDict):
    x: int
    y: int
    panelId: int


class PanelPositions(TypedDict):
    positionData: list[PanelPosition]


class PanelLayout(TypedDict):
    layout: PanelPositions


class NanoleafInfo(TypedDict):
    """The parts of the panel's device info that setup reads."""

    model: str
    # The name it announces by mDNS, printed on the controller. Not checked: it
    # works without one.
    name: NotRequired[object]
    # Left out by the Matter WiFi Essentials devices.
    panelLayout: NotRequired[PanelLayout]


class LengthReply(TypedDict):
    numLEDs: int


class OnReply(TypedDict):
    """Whether the panel is on."""

    value: bool


class StreamControlReply(TypedDict):
    """A v1 panel's reply to the switch to UDP streaming."""

    streamControlIpAddr: str
    streamControlPort: Annotated[int, Field(ge=1, le=65535)]
    streamControlProtocol: str


ReplyT = TypeVar("ReplyT")
TOKEN_REPLY = TypeAdapter(TokenReply)
INFO_REPLY = TypeAdapter(NanoleafInfo)
LENGTH_REPLY = TypeAdapter(LengthReply)
STREAM_CONTROL_REPLY = TypeAdapter(StreamControlReply)
EFFECT_REPLY = TypeAdapter(str)
ON_REPLY = TypeAdapter(OnReply)


@contextmanager
def errors_without_the_url() -> Generator[None, None, None]:
    """Around a request to the panel: an error that quotes the request's
    URL, which holds the panel's token, is raised as one that does not."""
    try:
        yield
    except (aiohttp.ClientResponseError, aiohttp.InvalidURL) as error:
        raise aiohttp.ClientError(
            f"broken HTTP answer ({type(error).__name__})"
        ) from None


def refused_because(status: int) -> Told:
    """What to tell people about a frame or a switch to streaming that the
    panel answered with this HTTP status."""
    if status in (401, 403):
        return Message(
            "nanoleaf_login_not_accepted", "The Nanoleaf no longer accepts LedFx."
        )
    return Message("nanoleaf_refused_frame", "The Nanoleaf refused what LedFx sent.")


async def put_tcp_frame(
    session: aiohttp.ClientSession, url: str, anim_data: str
) -> int:
    """Send one frame to the panel as a custom animation; the panel's
    HTTP status."""
    with errors_without_the_url():
        async with session.put(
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
            timeout=aiohttp.ClientTimeout(total=SHORT_REQUEST_TIMEOUT_S),
            allow_redirects=False,  # as in _get_reply
        ) as response:
            return response.status


@dataclass(frozen=True)
class StreamingCommandReply:
    """The panel's answer to the switch to UDP streaming."""

    status: int
    # The UDP port a v1 panel names for the stream. None from a v2 panel,
    # which answers with no body, or from a reply without a port.
    stream_port: int | None


async def put_udp_command(
    session: aiohttp.ClientSession, url: str, version: int
) -> StreamingCommandReply:
    """Tell the panel to take frames over UDP (external control)."""
    with errors_without_the_url():
        async with session.put(
            url + "/effects",
            json={
                "write": {
                    "command": "display",
                    "animType": "extControl",
                    "extControlVersion": f"v{version}",
                }
            },
            timeout=aiohttp.ClientTimeout(total=SHORT_REQUEST_TIMEOUT_S),
            allow_redirects=False,  # as in _get_reply
        ) as response:
            if version != 1 or response.status != 200:
                return StreamingCommandReply(response.status, stream_port=None)
            try:
                reply = STREAM_CONTROL_REPLY.validate_python(
                    await response.json(content_type=None)
                )
            except ValueError:
                return StreamingCommandReply(response.status, stream_port=None)
            return StreamingCommandReply(response.status, reply["streamControlPort"])


async def new_token(address: str, port: int) -> str | None:
    """The token that the panel makes for LedFx, or None until somebody has let it
    pair. Raises an aiohttp.ClientError or TimeoutError when nobody answers, and
    OddReply for what isn't a panel's answer."""
    with errors_without_the_url():
        async with (
            aiohttp.ClientSession() as session,
            session.post(
                f"http://{address}:{port}/api/v1/new",
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
                allow_redirects=False,  # as in _get_reply
            ) as response,
        ):
            if response.status in (401, 403):
                return None
            body = await response.read()
    if response.status == 200:
        try:
            return TOKEN_REPLY.validate_json(body)["auth_token"]
        except ValueError:  # its text can hold the token
            pass
    raise OddReply(
        "Something answers, but not like a Nanoleaf",
        told=NOT_A_NANOLEAF(address=address),
    )


async def ask_for_external_control(
    session: aiohttp.ClientSession, url: str
) -> SessionAnswer:
    """Ask the panel whether it still takes frames over UDP, and if it does
    not say so, whether it is on."""
    try:
        effect_reply = await read_answer(session, url + "/effects/select")
        try:
            effect = EFFECT_REPLY.validate_json(effect_reply)
        except ValueError:  # firmware that does not know the request, say
            effect = None
        if effect == EXTERNAL_CONTROL:
            return SessionAnswer.STREAMS
        on = ON_REPLY.validate_json(await read_answer(session, url + "/state/on"))
    except (aiohttp.ClientError, TimeoutError):
        return SessionAnswer.NO_ANSWER
    except ValueError:
        return SessionAnswer.UNCLEAR
    if not on["value"]:
        return SessionAnswer.GIVEN_AWAY
    return SessionAnswer.MAY_STREAM if effect is None else SessionAnswer.STOPPED


async def read_answer(session: aiohttp.ClientSession, url: str) -> bytes:
    """What the panel answers to a GET of url. Raises an aiohttp.ClientError
    if it is busy or still starting."""
    async with session.get(
        url,
        timeout=aiohttp.ClientTimeout(total=SHORT_REQUEST_TIMEOUT_S),
        allow_redirects=False,  # as in _get_reply
    ) as response:
        if response.status >= 500:
            raise aiohttp.ClientError(f"HTTP {response.status}")
        return await response.read()


def check_nanoleaf_layout(version: int, panel_ids: tuple[int, ...]) -> None:
    """Refuse a layout NanoleafSender refuses: a version other than 1 or 2,
    no panels, more than one datagram holds, a repeated panel ID, or one
    out of the version's range."""
    if type(version) is not int or version not in MOST_PANELS:
        raise ValueError("version must be 1 or 2")
    if not isinstance(panel_ids, tuple):
        raise TypeError("panel_ids must be an immutable tuple")
    if not 1 <= len(panel_ids) <= MOST_PANELS[version]:
        raise BadValue(
            LAYOUT_NOT_USABLE, v1_text="panel IDs must be unique and fit one datagram"
        )
    if len(set(panel_ids)) != len(panel_ids):
        raise BadValue(
            LAYOUT_NOT_USABLE, v1_text="panel IDs must be unique and fit one datagram"
        )
    highest_id = 255 if version == 1 else 65535
    for panel_id in panel_ids:
        if type(panel_id) is not int:
            raise TypeError("panel ID must be an int")
        if not 0 <= panel_id <= highest_id:
            raise BadValue(
                LAYOUT_NOT_USABLE,
                v1_text=f"panel ID must be between 0 and {highest_id}",
            )


@dataclass(frozen=True)
class TcpFrame:
    """A frame for a panel in TCP mode, as its animData."""

    anim_data: str
    # The black frame flushed as the device stops darkens the panel, so it
    # is still sent once the output has closed.
    is_black: bool


class NanoleafTcpOutput:
    """A panel in TCP mode. Each frame goes to the panel as a custom
    animation in an HTTP PUT, one PUT at a time, awaited on the loop
    (NanoleafDevice._send_tcp_frames). A frame sent while a PUT is in
    flight replaces any frame still waiting, so a slow panel never holds
    up rendering."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        version: int,
        panel_ids: tuple[int, ...],
        loop: asyncio.AbstractEventLoop,
        attempt: OpenAttempt,
    ) -> None:
        self.session = session
        self.url = url
        # Of the UDP protocol: it sets the panel IDs a layout may have.
        self.version = version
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
        # A frame it refuses raises here, on the render thread, as
        # NanoleafSender.send does in UDP mode.
        anim_data = encode_nanoleaf_anim_data(frame, self.version, self.panel_ids)
        tcp_frame = TcpFrame(anim_data=anim_data, is_black=not frame.any())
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
        sent: NanoleafDevice._disconnect awaits them."""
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


NanoleafOutput = ConnectionlessOutput[NanoleafSender] | NanoleafTcpOutput


class NanoleafDevice(NetworkedDevice[NanoleafOutput]):
    """
    Dedicated Nanoleaf device support
    This class fetches its config (px count, etc) from the Nanoleaf device
    at launch, and lets the user choose a sync mode to use.

    UDP mode streams through a NanoleafSender, once a PUT has switched the
    panel to external control: to the port a v1 panel names in its reply,
    or to udp_port. A panel that stops taking frames shows offline
    (ConnectionlessOutput), and one that left external control while it did
    not answer is switched to it again (SessionWatch). TCP mode sends each frame as an HTTP PUT
    (NanoleafTcpOutput). Switching modes closes the old output before the
    new one opens: the last TCP frame's PUT has ended before the UDP
    command is sent, so no TCP frame reaches a panel in UDP mode.

    Every request to the panel goes through one aiohttp session, so they
    share a kept-alive connection. It opens with the first request and
    closes when the output stops, and at shutdown.
    """

    NAME = "Nanoleaf"
    SUMMARY = "Nanoleaf light panels."
    FINDER = NANOLEAF_FINDER
    # UDP never waits; in TCP mode the loop sends.
    SENDS_CAN_WAIT = False

    class Config(NetworkedDevice.Config):
        port: Annotated[
            int,
            OutputSetting(),
            InForms(
                help="The network port that the panels listen on. For a Nanoleaf, it's "
                "16021.",
                advanced=True,
            ),
        ] = Field(16021, description="port")
        udp_port: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Port for colors",
                help="The network port that receives the colors over UDP. It's 60222 on "
                "nearly every Nanoleaf.",
                advanced=True,
            ),
        ] = Field(60222, description="port")
        auth_token: Annotated[
            str | None,
            Secret(),
            OutputSetting(),
            InForms(
                title="Access token",
                help="The key that lets LedFx control the panels. Leave it empty: LedFx "
                "gets one when you hold down their power button for 5 to 7 seconds.",
            ),
        ] = Field(
            None, description="Auth token", json_schema_extra={X_OMIT_DEFAULT: True}
        )
        sync_mode: Annotated[
            Literal["TCP", "UDP"],
            OutputSetting(),
            InForms(
                title="How LedFx sends to Nanoleaf",
                help="How the colors travel over your network. Change it only if the "
                "panels show nothing.",
                choice_help={
                    "UDP": "Faster, and right for most.",
                    "TCP": "Slower. Try it if the panels stay dark.",
                },
                advanced=True,
            ),
        ] = Field("UDP", description="Streaming protocol to Nanoleaf device")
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

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        # Opened with the first request to the panel; loop only.
        self._session: aiohttp.ClientSession | None = None
        # Watches the panel of the UDP output, while there is one; loop only.
        self._watch: SessionWatch | None = None
        # Where it was asked for its name: the address in the settings, if that hasn't
        # changed since, and what it resolved to.
        self._asked_who_at: tuple[str, IPv4Address | None] | None = None

    def _http(self) -> aiohttp.ClientSession:
        """The session for requests to the panel, opened if there is none.
        Loop only."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _close_http(self) -> None:
        """Close the session, and its connection to the panel. Loop only."""
        session = self._session
        self._session = None
        if session is not None:
            await session.close()

    @override
    def config_updated(self, config):
        super().config_updated(config)
        if self._asked_who_at and self._asked_who_at[0] != self.config.ip_address:
            self._asked_who_at = None
        if not self._output_changed():
            return
        if self.config.model is not None and not self._panel_ids():
            # Setup has read the panels: no output can open without them,
            # so the running one is kept.
            raise BadValue(
                Message(
                    "nanoleaf_layout_not_clearable",
                    "The panel layout of a Nanoleaf can't be cleared.",
                ),
                v1_text=f"{self.name}: the Nanoleaf panel layout cannot be cleared",
            )
        if self.config.sync_mode == "UDP":
            self._check_panel_ids()

    def url(self, token: str | None, destination: IPv4Address | None = None) -> str:
        host = (
            self.config.ip_address if destination is None else address_text(destination)
        )
        return f"http://{host}:{self.config.port}/api/v1/{token}"

    def _panel_ids(self) -> tuple[int, ...]:
        # Empty until setup reads the layout from the device.
        pixel_layout = self.config.pixel_layout or []
        return tuple(panel["panelId"] for panel in pixel_layout)

    def _udp_version(self) -> int:
        return 1 if self.config.model == LightPanelModel else 2

    def _check_panel_ids(self) -> None:
        """Refuse a layout the UDP sender would refuse, before the live output
        is retired for it. Nothing to check before setup reads the layout."""
        panel_ids = self._panel_ids()
        if not panel_ids:
            return
        check_nanoleaf_layout(self._udp_version(), panel_ids)

    async def _ask_who_it_is(
        self, url: str, address: str, destination: IPv4Address, attempt: OpenAttempt
    ) -> None:
        """Learn its name, when setup didn't at this address: somebody has changed
        that since, or it didn't answer then."""
        if self._asked_who_at == (address, destination):
            return
        try:
            info = await self._get_reply(
                url, SHORT_REQUEST_TIMEOUT_S, "info", INFO_REPLY
            )
        except ValueError:
            return  # it can get frames all the same: ask again when it next connects
        with self.device_lock:
            if attempt.is_current():
                self._remember_name(info, address, destination)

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
            address = self.config.ip_address
        if not panel_ids:
            raise OutputNotReady(
                "setup has not read the panel layout yet",
                told=Message(
                    "nanoleaf_layout_not_read",
                    "LedFx has not read the layout of the Nanoleaf's panels yet.",
                ),
            )
        session = self._http()
        if sync_mode == "TCP":
            await self._ask_who_it_is(url, address, destination, attempt)
            output = NanoleafTcpOutput(
                session, url, version, panel_ids, self._context.loop, attempt
            )
            output.sending = self._context.loop.create_task(
                self._send_tcp_frames(output)
            )
            return output
        try:
            with self._asking(destination, no_answer=NO_NANOLEAF_ANSWERED):
                reply = await put_udp_command(session, url, version)
        except (aiohttp.ClientError, TimeoutError) as error:
            raise OutputNotReady(
                f"Nanoleaf did not answer the streaming command: {error!r}"
            ) from error
        if not 200 <= reply.status < 300:
            told = refused_because(reply.status)
            raise OutputNotReady(
                f"Nanoleaf rejected streaming activation: HTTP {reply.status}",
                told=told,
            )
        await self._ask_who_it_is(url, address, destination, attempt)
        stream_port = udp_port
        if version == 1:
            if reply.stream_port is None:
                _LOGGER.warning(
                    "%s named no stream port: streaming to port %s",
                    self.log_name,
                    udp_port,
                )
            else:
                stream_port = reply.stream_port
        sender = NanoleafSender(
            destination=destination,
            port=stream_port,
            version=version,
            panel_ids=panel_ids,
        )
        output = ConnectionlessOutput(sender, self._supervisor, self.log_name)
        self._watch = SessionWatch(
            self._context.loop,
            self.log_name,
            ask=lambda: ask_for_external_control(session, url),
            frames_sent=lambda: output.frames_sent,
            report_forgotten=lambda: self._supervisor.report_lost(
                output,
                "the Nanoleaf left external control",
                told=Message(
                    "nanoleaf_stopped_streaming",
                    "The Nanoleaf stopped showing LedFx's colors.",
                ),
            ),
            unanswered_when_away=2,
        )
        return output

    async def _send_tcp_frames(self, output: NanoleafTcpOutput) -> None:
        """Send output's newest frame, one PUT at a time, until it closes
        and no frame waits."""
        refused_in_a_row = 0
        while True:
            tcp_frame = output.take_waiting_frame()
            if tcp_frame is None:
                if output.closed:
                    return
                await output.wake.wait()
                output.wake.clear()
                continue
            try:
                status = await put_tcp_frame(
                    output.session, output.url, tcp_frame.anim_data
                )
            except TimeoutError as error:
                self._supervisor.report_lost(
                    output, f"WriteTCP failure, is the Nanoleaf powered? {error!r}"
                )
            except aiohttp.ClientError as error:
                # The next frame waiting is still sent: the black frame
                # flushed as the device stops must darken the panel. The
                # report about an output no longer published is ignored.
                self._supervisor.report_lost(output, f"WriteTCP failure: {error!r}")
            except Exception:
                _LOGGER.exception(
                    "Device %s: sending a TCP frame failed", self.log_name
                )
                self._supervisor.report_lost(output, "WriteTCP failure")
                return
            else:
                if 200 <= status < 300:
                    refused_in_a_row = 0
                    continue
                refused_in_a_row += 1
                if (
                    status in LASTING_REFUSALS
                    or 300 <= status < 400
                    or refused_in_a_row >= MOST_REFUSED_IN_A_ROW
                ):
                    told = refused_because(status)
                    self._supervisor.report_lost(
                        output, f"Nanoleaf refused a frame: HTTP {status}", told=told
                    )

    @override
    async def _disconnect(self, output: NanoleafOutput) -> None:
        if self._watch is not None:
            await self._watch.stop()
            self._watch = None
        output.close()
        if isinstance(output, NanoleafTcpOutput) and output.sending is not None:
            # Wait for the PUT in flight, so no TCP frame reaches the panel
            # after whatever opens next (the UDP streaming command).
            await asyncio.gather(output.sending, return_exceptions=True)
        await self._close_http()

    @override
    async def _drain(self) -> None:
        # Setup may have opened the session with no output to close it.
        await self._close_http()

    @contextmanager
    def _failure_to_fetch(self, what: str) -> Generator[None, None, None]:
        """Around a request to the panel: a ValueError naming what if the panel
        does not answer in time, or its answer is broken."""
        destination = self.destination
        asking = (
            nullcontext()
            if destination is None
            else self._asking(
                destination, no_answer=NO_NANOLEAF_ANSWERED, answered=ServerErrorReply
            )
        )
        try:
            with asking, errors_without_the_url():
                yield
        except (aiohttp.ClientError, TimeoutError) as e:
            raise ValueError(
                f"{self.name} could not fetch Nanoleaf {what}: {e!r}"
            ) from e

    async def _new_token(self) -> str:
        _LOGGER.info("acquiring nanoleaf auth token...")
        with self._failure_to_fetch("auth token"):
            async with self._http().post(
                self.url("new"),
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
                allow_redirects=False,  # as in _get_reply
            ) as response:
                if response.status == 200:
                    reply = await self._read_reply(response, TOKEN_REPLY)
                    return reply["auth_token"]

        raise NotPaired(
            "No token, press sync button first", told=NANOLEAF_BUTTON_NOT_PRESSED
        )

    async def _read_reply(
        self, response: aiohttp.ClientResponse, reply: TypeAdapter[ReplyT]
    ) -> ReplyT:
        """The panel's answer, as the reply it should be. The OddReply for any
        other answer does not quote it: it can hold a token."""
        try:
            return reply.validate_python(await response.json(content_type=None))
        except ValidationError as error:
            bad_answer = error
        except ValueError:  # not JSON
            bad_answer = None
        raise (ServerErrorReply if response.status >= 500 else OddReply)(
            f"{self.name}: something answered, but not like a Nanoleaf "
            f"(HTTP {response.status}). Check its IP address and port",
            told=NOT_A_NANOLEAF(address=self.config.ip_address),
            bad_answer=bad_answer,
        )

    async def _get_reply(
        self, url: str, timeout_s: float, what: str, reply: TypeAdapter[ReplyT]
    ) -> ReplyT:
        """GET url from the panel, as the reply it should be; a ValueError
        naming what if the panel does not answer in time, or answers
        something else."""
        with self._failure_to_fetch(what):
            async with self._http().get(
                url,
                timeout=aiohttp.ClientTimeout(total=timeout_s),
                # A redirect could take the token to another host.
                allow_redirects=False,
            ) as response:
                try:
                    return await self._read_reply(response, reply)
                except OddReply as error:
                    if response.status in (401, 403):
                        raise RefusedConfig(
                            Message(
                                "nanoleaf_token_not_accepted",
                                "The Nanoleaf does not accept this access token. "
                                "Clear it, hold the Nanoleaf's power button for "
                                "5 to 7 seconds, until its lights flash, then "
                                "try again.",
                            ),
                            setting="auth_token",
                            with_ids="The Nanoleaf does not accept this auth_token. "
                            "Clear it, hold the Nanoleaf's power button for "
                            "5 to 7 seconds, until its lights flash, then "
                            "try again",
                            bad_answer=error.bad_answer,
                        ) from None
                    raise

    def _check_target(self, target: tuple[str, int], what: str) -> None:
        """Refuse a result fetched from an address the device no longer has.

        The device's config can change while a request is awaited.
        """
        if (self.config.ip_address, self.config.port) != target:
            raise BadValue(
                Message(
                    "nanoleaf_address_changed",
                    "The Nanoleaf's address changed in the meantime. Try again.",
                ),
                v1_text=f"{self.name}: the address changed while fetching {what}; "
                "try again",
            )

    def _remember_name(
        self, info: NanoleafInfo, address: str, destination: IPv4Address | None
    ) -> None:
        """Which Nanoleaf it is, to know it at another address than this one."""
        self._asked_who_at = (address, destination)
        announced_name = info.get("name")
        if (
            isinstance(announced_name, str)
            and announced_name
            and announced_name != self.hardware_id
        ):
            self.store_hardware_id(announced_name)

    async def async_initialize(self):
        await super().async_initialize()

        auth_token = self.config.auth_token
        target = (self.config.ip_address, self.config.port)

        if not auth_token:
            auth_token = await self._new_token()
            self._check_target(target, "the auth token")
            self.update_config({"auth_token": auth_token})

        _LOGGER.info("fetching nanoleaf's device info...")

        nanoleaf_config = await self._get_reply(
            self.url(auth_token), REQUEST_TIMEOUT_S, "info", INFO_REPLY
        )
        self._check_target(target, "the device info")

        _LOGGER.debug("nanoleaf config response: %s", nanoleaf_config)

        self._remember_name(nanoleaf_config, target[0], self.destination)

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
            length_response = await self._get_reply(
                self.url(auth_token) + "/length",
                SHORT_REQUEST_TIMEOUT_S,
                "LED length",
                LENGTH_REPLY,
            )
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

        try:
            self.update_config(config)
        except ValidationError as error:
            raise OddReply(
                f"{self.name} reported an unusable layout",
                told=LAYOUT_NOT_USABLE,
            ) from error

        self.activate()
