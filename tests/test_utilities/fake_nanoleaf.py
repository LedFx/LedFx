"""A Nanoleaf panel's HTTP API, served by aiohttp on 127.0.0.1 (and on
127.0.0.2, the same port, for a panel that moved, where that address is
local), as
NanoleafDevice talks to it: the auth token, the device info and LED
count, the switch to external control (UDP streaming), and custom
animation frames (TCP mode)."""

import asyncio
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address

import pytest
from aiohttp import web
from ledfx_senders import NanoleafSender

TOKEN = "token"
# A second address the panel answers at, for a device that moves.
MOVED_ADDRESS = "127.0.0.2"
# The UDP port a v1 panel names in its reply to the external control
# command (Light Panels, NL22).
V1_STREAM_PORT = 60221
# The effect a panel names while it takes frames over UDP.
EXTERNAL_CONTROL = "*ExtControl*"


@dataclass(frozen=True)
class PanelRequest:
    """One request the panel received."""

    method: str
    path: str
    # The Host header: the address the device sent the request to.
    host: str


class FakeNanoleaf:
    """The panel's state and what it has received. Set the attributes
    to change how it answers."""

    def __init__(self, info: dict[str, object]) -> None:
        self.info = info
        self.led_count = 3
        # Whether someone has held the panel's button, so it gives a token.
        self.pairing = True
        self.requests: list[PanelRequest] = []
        # The animData of each custom animation frame, in order.
        self.frames: list[str] = []
        # The extControlVersion of each external control command.
        self.commands: list[str] = []
        self.command_status = 200
        # The effect the panel runs, and how often it was asked for it.
        self.selected_effect = "*Solid*"
        self.effect_reads = 0
        self.effect_status = 200
        # How many of the next questions for the effect get no answer.
        self.effect_reads_to_miss = 0
        self.is_on = True
        self.on_status = 200
        self.frame_status = 200
        # None: a v1 reply that names no port.
        self.stream_port: int | None = V1_STREAM_PORT
        # Cleared, a frame waits for it before the panel takes it.
        self.release_frames = asyncio.Event()
        self.release_frames.set()
        # Set when a frame's request arrives, before it waits.
        self.frame_started = asyncio.Event()
        # The panel drops the connection instead of taking this frame.
        self.drop_frame: str | None = None
        # "frame" and "command", in the order the panel took them.
        self.history: list[str] = []
        # Cleared, a request for the device info waits for it.
        self.release_info = asyncio.Event()
        self.release_info.set()
        self.info_started = asyncio.Event()
        # The peer port of each connection a request came on.
        self.connections: set[int] = set()
        self._frame_arrived = asyncio.Event()
        self.port = 0
        # Whether the panel also answers at MOVED_ADDRESS: not where only
        # 127.0.0.1 is a local address (macOS).
        self.answers_at_moved_address = False
        self._server: web.Server | None = None

    def open_connections(self) -> int:
        """How many connections to the panel are open now."""
        assert self._server is not None
        return len(self._server.connections)

    async def wait_for_frames(self, count: int, timeout: float = 2.0) -> None:
        async with asyncio.timeout(timeout):
            while len(self.frames) < count:
                self._frame_arrived.clear()
                await self._frame_arrived.wait()

    def _record(self, request: web.Request) -> None:
        self.requests.append(PanelRequest(request.method, request.path, request.host))
        peer = (
            request.transport.get_extra_info("peername") if request.transport else None
        )
        if peer is not None:
            self.connections.add(peer[1])

    async def new_token(self, request: web.Request) -> web.Response:
        self._record(request)
        if not self.pairing:
            return web.Response(status=403)
        return web.json_response({"auth_token": TOKEN})

    async def refuse_token(self, request: web.Request) -> web.Response:
        self._record(request)
        return web.Response(status=401)

    async def get_info(self, request: web.Request) -> web.Response:
        self._record(request)
        self.info_started.set()
        await self.release_info.wait()
        return web.json_response(self.info)

    async def get_length(self, request: web.Request) -> web.Response:
        self._record(request)
        return web.json_response({"numLEDs": self.led_count})

    async def get_effect(self, request: web.Request) -> web.Response:
        self._record(request)
        self.effect_reads += 1
        if self.effect_reads_to_miss:
            self.effect_reads_to_miss -= 1
            return web.Response(status=503)
        if self.effect_status != 200:
            return web.Response(status=self.effect_status)
        return web.json_response(self.selected_effect)

    async def get_on(self, request: web.Request) -> web.Response:
        self._record(request)
        if self.on_status != 200:
            return web.Response(status=self.on_status)
        return web.json_response({"value": self.is_on})

    async def put_effect(self, request: web.Request) -> web.Response:
        self._record(request)
        write = (await request.json())["write"]
        if write["animType"] == "custom":
            self.frame_started.set()
            await self.release_frames.wait()
            if write["animData"] == self.drop_frame:
                assert request.transport is not None
                request.transport.close()
                return web.Response(status=500)
            self.frames.append(write["animData"])
            self.history.append("frame")
            self._frame_arrived.set()
            return web.Response(status=self.frame_status)
        self.commands.append(write["extControlVersion"])
        self.history.append("command")
        if self.command_status != 200:
            return web.Response(status=self.command_status)
        self.selected_effect = EXTERNAL_CONTROL
        if write["extControlVersion"] == "v1" and self.stream_port is None:
            return web.json_response({"streamControlProtocol": "udp"})
        if write["extControlVersion"] == "v1":
            return web.json_response(
                {
                    "streamControlIpAddr": "127.0.0.1",
                    "streamControlPort": self.stream_port,
                    "streamControlProtocol": "udp",
                }
            )
        return web.Response(status=204)


@asynccontextmanager
async def running_nanoleaf(
    info: dict[str, object] | None = None,
) -> AsyncGenerator[FakeNanoleaf, None]:
    """Serve a fake panel on 127.0.0.1 until the block ends; its port is
    FakeNanoleaf.port. Where 127.0.0.2 is a local address it answers
    there on the same port too, so a test can move the device to a new
    address (see require_moved_address)."""
    panel = FakeNanoleaf(info if info is not None else {"model": "NL29"})
    app = web.Application()
    app.router.add_post("/api/v1/new", panel.new_token)
    app.router.add_get(f"/api/v1/{TOKEN}", panel.get_info)
    app.router.add_get(f"/api/v1/{TOKEN}/length", panel.get_length)
    app.router.add_put(f"/api/v1/{TOKEN}/effects", panel.put_effect)
    app.router.add_get(f"/api/v1/{TOKEN}/effects/select", panel.get_effect)
    app.router.add_get(f"/api/v1/{TOKEN}/state/on", panel.get_on)
    app.router.add_get("/api/v1/{other_token}", panel.refuse_token)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listening.bind(("127.0.0.1", 0))
    panel.port = listening.getsockname()[1]
    await web.SockSite(runner, listening).start()
    moved = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        moved.bind((MOVED_ADDRESS, panel.port))
    except OSError:
        moved.close()
    else:
        await web.SockSite(runner, moved).start()
        panel.answers_at_moved_address = True
    panel._server = runner.server
    try:
        yield panel
    finally:
        panel.release_frames.set()
        panel.release_info.set()
        await runner.cleanup()


def require_moved_address(panel: FakeNanoleaf) -> None:
    """Skip a test that moves the device to MOVED_ADDRESS where the panel
    can't answer there (macOS has only 127.0.0.1)."""
    if not panel.answers_at_moved_address:
        pytest.skip(f"{MOVED_ADDRESS} is not a local address here")


class CaptureNanoleafSenders:
    """Builds Nanoleaf senders that capture their datagrams, in place of
    NanoleafSender: patch ledfx.devices.nanoleaf.NanoleafSender with
    side_effect=capture.sender."""

    def __init__(self) -> None:
        self.senders: list[NanoleafSender] = []
        self.ports: list[int] = []

    def sender(
        self,
        *,
        destination: IPv4Address,
        port: int,
        version: int,
        panel_ids: tuple[int, ...],
    ) -> NanoleafSender:
        sender = NanoleafSender._test_sender(
            destination=destination,
            port=port,
            version=version,
            panel_ids=panel_ids,
            mode="capture",
        )
        self.senders.append(sender)
        self.ports.append(port)
        return sender

    def datagrams(self) -> int:
        return sum(len(sender._engine.captures()) for sender in self.senders)
