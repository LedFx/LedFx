import asyncio
import json
import logging
from json import JSONDecodeError
from typing import TYPE_CHECKING

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.websocket_stop import call_on_stop, close_socket
from ledfx.client_log import RateLimited
from ledfx.errors import Invalid

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


class LogEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/log"

    def __init__(self, ledfx):
        super().__init__(ledfx)
        self.logwebsocket = LogWebsocket(ledfx)

    async def post(self, request: web.Request) -> web.Response:
        """
        Accepts log messages from the frontend, with per-IP rate limiting.
        """

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        text = data.get("text", "")
        if not isinstance(text, str):
            return await self.invalid_request("Text must be an ASCII string.")

        try:
            self._ledfx.client_log.write(text, request.remote or "unknown")
        except RateLimited as error:
            return await self.invalid_request(error.detail, type="warning")
        except Invalid as error:
            return await self.invalid_request(error.detail)
        return await self.bare_request_success({"status": "success"})

    async def get(self, request: web.Request) -> web.Response:
        if self._ledfx.stopping:
            return await self.invalid_request("LedFx is stopping", resp_code=503)
        return await self.logwebsocket.handle(request)


def _to_json(fields: dict[str, object]) -> str:
    """A library can log a field that JSON has no type for: send its str()."""
    return json.dumps(fields, default=str)


class LogWebsocket:
    """Sends the log to each client, on a websocket and with tasks of its own."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        """Serve one client until it leaves or LedFx stops."""
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        _LOGGER.info("Logging websocket opened")

        receiver = asyncio.current_task()
        assert receiver is not None
        sender = asyncio.create_task(self._send_records(socket))

        def stop_serving() -> None:
            receiver.cancel()

        remove_listener = call_on_stop(self._ledfx, stop_serving)
        try:
            async for _ignored in socket:
                pass
        except asyncio.CancelledError:
            _LOGGER.info("Logging connection cancelled")
        finally:
            remove_listener()
            # Cancelled first: it may be waiting for room to send, and the
            # close frame can't pass it. gather, as it raises CancelledError
            # if it never started: the stop can begin while this websocket is
            # opening.
            sender.cancel()
            await close_socket(self._ledfx, request, socket)
            await asyncio.gather(sender, return_exceptions=True)
            _LOGGER.info("Logging websocket closed")

        return socket

    async def _send_records(self, socket: web.WebSocketResponse) -> None:
        with self._ledfx.log_queue.reader() as records:
            try:
                while True:
                    record = await records.get()
                    await socket.send_json(record.__dict__, dumps=_to_json)
            except ConnectionResetError:
                _LOGGER.info("Logging connection reset")
            except Exception:
                _LOGGER.exception("Unexpected Exception")
