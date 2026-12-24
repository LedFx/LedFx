"""A Spotify Soloist on loopback, for tests of the Spotify integration. It speaks as
https://developer.spotify.com/personal/documentation/soloist/reference/websocket-api
says, and as the real 2.1.1.10 does (#3138)."""

import time
from collections.abc import Sequence
from types import TracebackType
from typing import Self

from aiohttp import web
from aiohttp.test_utils import TestServer
from pydantic import JsonValue

NOT_CHOSEN_YET: JsonValue = {
    "type": "auth_state",
    "logged_in": False,
    "is_active": False,
    "device_name": "LedFx",
}
CHOSEN: dict[str, JsonValue] = {
    "type": "auth_state",
    "logged_in": True,
    "is_active": True,
    "device_name": "LedFx",
}


def this_speaker(is_active: bool) -> JsonValue:
    """Whether the account plays on this one, not on a phone, for example."""
    return {
        "type": "device_changed",
        "is_active": is_active,
        "device_name": "LedFx",
    }


def entity(uri: str, name: str, **decorations: JsonValue) -> dict[str, JsonValue]:
    return {
        "uri": uri,
        "entity_type": uri.split(":")[1],
        "decorations": {"identity": {"name": name}, **decorations},
    }


SONG = entity(
    "spotify:track:2JRo0gjbX4GrCqBYdRohoo",
    "My Song",
    visual_identity={"cover": [{"url": "https://i.scdn.co/image/1", "size": "large"}]},
    parent={"entity": entity("spotify:album:4aawyAB9vmqN3uQ7FjRGTy", "My Album")},
    creators=[
        {"entity": entity("spotify:artist:1", "First Artist")},
        {"entity": entity("spotify:artist:2", "Second Artist")},
    ],
    playback={"duration_ms": 210000, "content_ratings": []},
)


def position(at_ms: int, *, seconds_ago: float = 0, speed: float = 1) -> JsonValue:
    then_ms = round((time.time() - seconds_ago) * 1000)
    return {"position_ms": at_ms, "timestamp_ms": then_ms, "speed": speed}


def playback_state(
    item: JsonValue,
    at: JsonValue,
    *,
    status: str = "playing",
    is_active: bool = True,
    takes: Sequence[str] = ("pause", "seek"),
) -> JsonValue:
    return {
        "type": "playback_state",
        "status": status,
        "audio_quality": {"tier": "lossless", "source_bit_depth": 24},
        "item": item,
        "context": {"uri": "", "entity_type": "", "decorations": {}},
        "position": at,
        "volume": 65,
        "is_active": is_active,
        "options": {"shuffle": False, "repeat": "off", "playback_speed": 1.0},
        "available_actions": {action: {} for action in takes},
    }


class FakeSoloist:
    """Use it in an `async with`: it stops at the end."""

    def __init__(self, *greeting: JsonValue, port: int | None = None) -> None:
        """greeting is what it sends to each client that connects."""
        self._greeting = greeting
        self.clients: list[web.WebSocketResponse] = []
        self.received: list[object] = []
        app = web.Application()
        app.router.add_get("/", self._open_websocket)
        self._server = TestServer(app, host="127.0.0.1", port=port)

    @property
    def port(self) -> int:
        assert self._server.port is not None
        return self._server.port

    async def __aenter__(self) -> Self:
        await self._server.start_server()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for socket in self.clients:
            await socket.close()
        await self._server.close()

    async def say(self, *messages: JsonValue) -> None:
        for socket in self.clients:
            for message in messages:
                await socket.send_json(message)

    async def _open_websocket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        for message in self._greeting:
            await socket.send_json(message)
        self.clients.append(socket)
        async for message in socket:
            self.received.append(message.json())
        return socket
