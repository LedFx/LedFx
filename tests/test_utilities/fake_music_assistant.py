"""A Music Assistant on loopback, for tests of its integration. What it says was
recorded from the real 2.11.0, whose API is at /api-docs of every server."""

import asyncio
import threading
import time
from email.utils import formatdate
from types import TracebackType
from typing import Self

from aiohttp import web
from aiohttp.test_utils import TestServer
from pydantic import JsonValue

from tests.test_utilities.fake_web import png_bytes
from tests.test_utilities.waiting import TIMEOUT_S

TOKEN = "eyJhbGciOiJIUzI1NiJ9.made-up.token"
# Where the server says it is: LedFx can't reach it there.
BASE_URL = "http://172.21.0.2:8095"

INFO: dict[str, JsonValue] = {
    "server_id": "90f8d271cfa24d2193966925738408ca",
    "server_version": "2.11.0",
    "schema_version": 133,
    "min_supported_schema_version": 28,
    "base_url": "http://172.21.0.2:8095",
    "homeassistant_addon": False,
    "onboard_done": True,
    "name": "Music Assistant (161c5d9a0233)",
    "status": "running",
    "internal_url": "http://172.21.0.2:8095",
    "external_url": None,
    "has_remote_access": False,
    "unsupported_install": False,
    "dev_mode": False,
    "unsupported_cpu": False,
}

RED_COVER = f"{BASE_URL}/imageproxy/bd81264fa8c869ed?size=512&fmt=jpg"
BLUE_COVER = f"{BASE_URL}/imageproxy/db17f738f528b5f9?size=512&fmt=jpg"

# The one that plays what people choose in Music Assistant.
_QUEUE: dict[str, JsonValue] = {
    "id": "pl672ef8ff9962",
    "name": "Music Assistant Queue",
    "passive": False,
    "is_input": False,
    "owner_player_id": None,
    "can_play_pause": True,
    "can_seek": True,
    "can_next_previous": True,
    "can_shuffle": False,
    "can_repeat": False,
    "shuffle_enabled": None,
    "repeat_mode": None,
    "account_id": None,
}

_PLAYER: dict[str, JsonValue] = {
    "player_id": "pl672ef8ff9962",
    "provider": "sendspin",
    "type": "player",
    "name": "Kitchen",
    "available": True,
    "device_info": {
        "model": "LedFx",
        "manufacturer": "LedFx Developers",
        "software_version": "2.2.0",
        "model_id": None,
        "manufacturer_id": None,
        "identifiers": {
            "uuid": "Bi2MWhxrZGK7eCLzEfvY0MGIfAU-oL4r6HwLiV7A3j8",
        },
    },
    "supported_features": [
        "play_media",
        "volume_set",
        "multi_device_dsp",
        "volume_mute",
        "set_members",
    ],
    "playback_state": "playing",
    "elapsed_time": None,
    "elapsed_time_last_updated": None,
    "powered": True,
    "volume_level": 100,
    "volume_muted": False,
    "group_members": [],
    "static_group_members": [],
    "can_group_with": [
        "pl17418e780862",
    ],
    "synced_to": None,
    "active_sound_mode": None,
    "sound_mode_list": [],
    "options": [],
    "active_source": "pl672ef8ff9962",
    "active_group": None,
    "current_media": {
        "uri": "library://track/3",
        "media_type": "track",
        "title": "Red Song",
        "artist": "First Artist",
        "album": "Red Album",
        "album_artist": "First Artist",
        "image_url": "http://172.21.0.2:8095/imageproxy/bd81264fa8c869ed6a6556776030c3270d82970804c80b00616759df6b6e021f?size=512&fmt=jpg",
        "palette": None,
        "duration": 200,
        "stream_duration": None,
        "source_id": "pl672ef8ff9962",
        "queue_item_id": "21fca488a6ec438b95ad68f87a60bd7a",
        "custom_data": None,
        "elapsed_time": 0,
        "elapsed_time_last_updated": 1798101640.84421,
    },
    "enabled": True,
    "hide_in_ui": False,
    "private": False,
    "expose_to_ha": True,
    "icon": "speaker",
    "group_volume": 100,
    "group_volume_muted": False,
    "extra_attributes": {},
    "power_control": "none",
    "volume_control": "native",
    "mute_control": "native",
    "output_protocols": [
        {
            "output_protocol_id": "native",
            "name": "Sendspin",
            "protocol_domain": "sendspin",
            "is_native": True,
            "priority": 0,
            "available": True,
            "derived_from": None,
        },
    ],
    "active_output_protocol": "native",
    "needs_setup": False,
    "setup_reason": None,
    "has_setup_flow": True,
    "sleep_timer_expires_at": None,
    "sleep_timer_mode": None,
    "active_source_audio": None,
    "legacy_ids": [],
    "last_seen": 1798101618.3379202,
    "unavailable_since": None,
    "protocols": [
        {
            "protocol_id": "Bi2MWhxrZGK7eCLzEfvY0MGIfAU-oL4r6HwLiV7A3j8",
            "domain": "sendspin",
            "provider": "sendspin",
            "role": "native",
            "available": True,
            "active": True,
        },
    ],
    "channel_layout": None,
    "display_name": "Kitchen",
    "state": "playing",
}


def media(
    title: str = "Red Song",
    *,
    image_url: str | None = RED_COVER,
    at: float = 0,
    seconds_ago: float = 0,
    clock: float = 0,
    **others: JsonValue,
) -> dict[str, JsonValue]:
    """A song that was at this second so long ago. clock is how many seconds the
    server's clock is ahead of LedFx's."""
    return {
        "uri": f"library://track/{title}",
        "media_type": "track",
        "title": title,
        "artist": "First Artist",
        "album": "Red Album",
        "album_artist": "First Artist",
        "image_url": image_url,
        "palette": None,
        "duration": 200,
        "stream_duration": None,
        "source_id": "kitchen",
        "queue_item_id": "c5c2ccd045b94e9fa2a648ac9dfdc9b6",
        "custom_data": None,
        "elapsed_time": at,
        "elapsed_time_last_updated": time.time() + clock - seconds_ago,
        **others,
    }


def player(
    name: str,
    playback_state: str,
    current_media: JsonValue = None,
    **others: JsonValue,
) -> dict[str, JsonValue]:
    """Its id is its name in lower case. elapsed_time is that of the sound it gets,
    which begins again at every seek."""
    return {
        **_PLAYER,
        "player_id": name.lower(),
        "name": name,
        "display_name": name,
        "playback_state": playback_state,
        "state": playback_state,
        "active_source": name.lower(),
        "source_list": [{**_QUEUE, "id": name.lower()}],
        "elapsed_time": 0.5,
        "elapsed_time_last_updated": time.time(),
        "current_media": current_media,
        **others,
    }


async def no_cover_is_fetched() -> None:
    """LedFx fetches a cover on a thread that nothing waits for, neither the end of a
    connection nor that of LedFx. Left behind by a test, it logs in a later one that
    there is no server any more: on Windows two seconds later."""
    # Looked at three times: one that was asked for just now has no thread yet, nor
    # has one that waited for another to end.
    quiet = 0
    async with asyncio.timeout(TIMEOUT_S):
        while quiet < 3:
            await asyncio.sleep(0.01)
            names = {thread.name for thread in threading.enumerate()}
            quiet = 0 if "Cover download" in names else quiet + 1


class FakeMusicAssistant:
    """Use it in an `async with`: it stops at the end."""

    def __init__(
        self,
        *players: dict[str, JsonValue],
        port: int | None = None,
        clock: float = 0,
        info: JsonValue = INFO,
        sends_to: str | None = None,
        answers: bool = True,
    ) -> None:
        """sends_to is another address that it sends those to who want to connect.
        answers is whether it says anything to those who are connected."""
        self._answers = answers
        self.players = list(players)
        self.info = info
        self._sends_to = sends_to
        self.pictures: dict[str, bytes] = {
            "bd81264fa8c869ed": png_bytes(8, 8),
            "db17f738f528b5f9": png_bytes(9, 9),
        }
        self.clients: list[web.WebSocketResponse] = []
        self.logins: list[JsonValue] = []
        self.commands: list[JsonValue] = []
        # What it was asked for pictures with.
        self.picture_requests: list[web.Request] = []
        self._clock = clock
        app = web.Application()
        app.router.add_get("/info", self._tell_info)
        app.router.add_get("/ws", self._open_websocket)
        app.router.add_get("/imageproxy/{id}", self._send_picture)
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
        # A cover still gets its answer. Not after the sockets are closed: LedFx
        # would connect again, and ask for the next.
        try:
            await no_cover_is_fetched()
        finally:
            for socket in self.clients:
                await socket.close()
            await self._server.close()

    async def say(self, *messages: JsonValue) -> None:
        for socket in self.clients:
            for message in messages:
                await socket.send_json(message)

    async def change(self, *players: dict[str, JsonValue]) -> None:
        for changed in players:
            others = [
                each
                for each in self.players
                if each["player_id"] != changed["player_id"]
            ]
            self.players = [*others, changed]
            await self.say(
                {
                    "event": "player_updated",
                    "object_id": changed["player_id"],
                    "data": changed,
                }
            )

    async def _tell_info(self, _: web.Request) -> web.Response:
        date = formatdate(time.time() + self._clock, usegmt=True)
        return web.json_response(self.info, headers={"Date": date})

    async def _send_picture(self, request: web.Request) -> web.Response:
        self.picture_requests.append(request)
        picture = self.pictures.get(request.match_info["id"])
        if picture is None:
            return web.Response(status=404)
        return web.Response(body=picture, content_type="image/png")

    async def _open_websocket(self, request: web.Request) -> web.WebSocketResponse:
        if self._sends_to is not None:
            raise web.HTTPFound(self._sends_to)
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.send_json(self.info)
        may_ask = False
        async for message in socket:
            asked = message.json()
            if not self._answers:
                continue
            answer: dict[str, JsonValue] = {"message_id": asked["message_id"]}
            match asked["command"]:
                case "auth":
                    self.logins.append(asked["args"]["token"])
                    may_ask = asked["args"]["token"] == TOKEN
                    if may_ask:
                        self.clients.append(socket)
                        answer |= {"result": {"authenticated": True}, "partial": False}
                    else:
                        answer |= {
                            "error_code": 23,
                            "details": "The access token is invalid or has expired.",
                            "data": None,
                        }
                case _ if not may_ask:
                    answer |= {
                        "error_code": 20,
                        "details": "Authentication is required.",
                        "data": None,
                    }
                case "players/all":
                    answer |= {"result": [*self.players], "partial": False}
                case command:
                    self.commands.append([command, asked["args"]])
                    answer |= {"result": None, "partial": False}
            await socket.send_json(answer)
        return socket
