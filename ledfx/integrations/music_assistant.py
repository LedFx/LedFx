"""Follows what plays on the speakers of a Music Assistant server, over its WebSocket."""

import asyncio
import logging
import time
from collections.abc import Mapping
from email.utils import parsedate_to_datetime
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Annotated

import aiohttp
from pydantic import BaseModel, Field, JsonValue, StringConstraints, ValidationError
from typing_extensions import override
from yarl import URL

from ledfx.configuration.fields import (
    HIDDEN,
    X_REQUIRED,
    CoercedInt,
    InForms,
    Secret,
)
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.connecting import stay_connected
from ledfx.devices.addresses import ADDRESS_NOT_FOUND, Host
from ledfx.errors import Conflict
from ledfx.integrations import Integration, Status, StoredData, told_of
from ledfx.loop_thread import log_failure_of
from ledfx.messages import Message, Sentence, Told
from ledfx.nowplaying.models import PlayerAction
from ledfx.nowplaying.providers.music_assistant import (
    MusicAssistantProvider,
    Player,
)
from ledfx.trouble import NO_ANSWER, TroubleCode

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Seconds that the server has for each answer, and that LedFx waits after a connection
# failed or ended.
ANSWER_TIMEOUT = 10
RETRY_AFTER = 5
# Seconds without a word from the server until LedFx asks whether it is still there.
HEARTBEAT = 10
# Of the API of Music Assistant 2.7, the first with a login.
_OLDEST_SCHEMA = 28
# Its answers to a token that it doesn't know, or that has expired.
_LOGIN_ERRORS = (20, 21, 23)

_TOO_OLD = Sentence(
    "music_assistant_too_old", "LedFx needs Music Assistant 2.7 or newer at {address}."
)
_NOT_MUSIC_ASSISTANT = Sentence(
    "music_assistant_not_recognised",
    "{address} didn't respond like Music Assistant.",
)
_TLS_NOT_ACCEPTED = Sentence(
    "music_assistant_tls_not_accepted",
    "Music Assistant at {address} did not accept TLS.",
)
_CERTIFICATE_NOT_TRUSTED = Sentence(
    "music_assistant_certificate_not_trusted",
    "The computer LedFx runs on doesn't trust Music Assistant's certificate at "
    "{address}.",
)


class _Asked(StrEnum):
    """What LedFx asks, by the message_id that the answer has too."""

    LOGIN = "login"
    PLAYERS = "players"
    CONTROL = "control"


class _TooOld(Exception):
    pass


class _TokenNotAccepted(Exception):
    pass


class _NotMusicAssistant(Exception):
    pass


class _ServerInfo(BaseModel):
    server_id: str
    schema_version: int


class _Message(BaseModel):
    """An event, or the answer to what LedFx asked under this id."""

    message_id: str | None = None
    result: JsonValue = None
    error_code: int | None = None
    event: str | None = None
    object_id: str | None = None
    data: JsonValue = None


class MusicAssistant(Integration):
    """Music Assistant Integration"""

    beta = False

    NAME = "Music Assistant"
    DESCRIPTION = "Know what plays on the speakers of Music Assistant"
    TITLE = "Music Assistant"
    SUMMARY = "LedFx knows which song is playing on your Music Assistant speakers."

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "Music Assistant",
            description="Name of this integration instance and associated settings",
            json_schema_extra={X_REQUIRED: True},
        )
        description: Annotated[str, HIDDEN] = Field(
            "Know what plays on the speakers of Music Assistant",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        ip_address: Annotated[
            Host,
            InForms(
                title="Address",
                help="The host name or IP address of Music Assistant. 127.0.0.1 is the computer LedFx runs on.",
            ),
        ] = Field(
            "127.0.0.1",
            description="Music Assistant's ip address or host name",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[
            CoercedInt,
            InForms(
                help="Where Music Assistant listens. It's 8095 unless you've changed "
                "it.",
                advanced=True,
            ),
        ] = Field(
            8095,
            description="Music Assistant's port",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        token: Annotated[
            str,
            StringConstraints(strip_whitespace=True),
            Secret(),
            InForms(
                title="Access token",
                help="Make one in Music Assistant, in your profile, and paste it here.",
            ),
        ] = Field("", description="Long-lived access token of Music Assistant")
        tls: Annotated[
            bool,
            InForms(
                title="Connect over TLS",
                help="Only if you switched it on in Music Assistant. The connection is encrypted, and the certificate is checked.",
            ),
        ] = Field(False, description="Connect to Music Assistant over TLS")
        speaker: Annotated[
            str,
            InForms(
                title="Speaker",
                help="The speaker to follow. Leave it empty for whichever one is "
                "playing.",
            ),
        ] = Field("", description="Id of the player to follow; empty for any")

    config = TypedConfig(Config)

    def __init__(
        self, ledfx: "LedFxCore", config: Config, active: bool, data: StoredData | None
    ) -> None:
        super().__init__(ledfx, config, active, data)
        self._url = URL.build(
            scheme="https" if self.config.tls else "http",
            host=self.config.ip_address,
            port=self.config.port,
        )
        self._speakers = MusicAssistantProvider(
            ledfx, self._url, self.config.speaker, self._control
        )
        self._websocket: aiohttp.ClientWebSocketResponse | None = None
        self._following: asyncio.Task[None] | None = None

    @classmethod
    @override
    def unusable_settings(cls, config: Mapping[str, object]) -> dict[str, Told]:
        if config["token"]:
            return {}
        return {
            "token": Message(
                "music_assistant_token_missing",
                "Enter a Music Assistant access token.",
            )
        }

    @property
    @override
    def address(self) -> str:
        return self.config.ip_address

    def speakers(self) -> list[Player]:
        """Those that people see in Music Assistant, by name. Raises Conflict when it
        is not connected."""
        if self.status != Status.CONNECTED:
            raise Conflict(
                Message(
                    "music_assistant_not_connected",
                    "The integration is not connected to Music Assistant.",
                )
            )
        shown = [player for player in self._speakers.players if not player.hide_in_ui]
        return sorted(shown, key=lambda player: player.name.casefold())

    @override
    async def connect(self, msg: str | None = None) -> None:
        await self._stop_following()
        self._following = asyncio.create_task(self._follow())
        log_failure_of(self._following)

    @override
    async def disconnect(self, msg: str | None = None) -> None:
        await self._stop_following()
        await super().disconnect(msg)

    @override
    async def deactivate(self) -> None:
        # Not later, as the base class: one with other settings may come after it.
        await self.deactivate_and_wait()

    async def _stop_following(self) -> None:
        following, self._following = self._following, None
        if following is not None:
            following.cancel()
            await asyncio.wait([following])

    async def _follow(self) -> None:
        """Connect again each time the connection ends, until cancelled or until the
        server refuses the token."""
        try:
            async with aiohttp.ClientSession(
                middlewares=[self._ask_only_the_server]
            ) as session:
                await stay_connected(
                    partial(self._listen, session),
                    self._connection_ended,
                    failures=(
                        _TooOld,
                        _NotMusicAssistant,
                        aiohttp.ClientError,
                        TimeoutError,
                    ),
                    retry_after=RETRY_AFTER,
                )
        except _TokenNotAccepted:
            _LOGGER.warning("%s does not accept LedFx's token", self.log_name)
            self._give_up(
                TroubleCode.WRONG_LOGIN,
                Message(
                    "music_assistant_token_not_accepted",
                    "Music Assistant doesn't accept the access token. Create a new one "
                    "there and enter it here.",
                ),
            )

    async def _ask_only_the_server(
        self, request: aiohttp.ClientRequest, send: aiohttp.ClientHandlerType
    ) -> aiohttp.ClientResponse:
        """The token is for the address that people entered. ws_connect() would follow
        the server to another one."""
        if request.url.origin() != self._url.origin():
            raise _NotMusicAssistant
        return await send(request)

    def _connection_ended(self, failure: Exception | None) -> None:
        _LOGGER.debug("The connection to %s ended: %r", self.log_name, failure)
        self._show_connected(False)
        match failure:
            case None:
                return
            case _TooOld():
                code, sentence = TroubleCode.TOO_OLD, _TOO_OLD
            case aiohttp.ClientConnectorDNSError():
                code, sentence = TroubleCode.UNKNOWN_HOST, ADDRESS_NOT_FOUND
            case aiohttp.ClientConnectorCertificateError():
                code, sentence = TroubleCode.SETTINGS, _CERTIFICATE_NOT_TRUSTED
            case aiohttp.ClientConnectorSSLError():
                code, sentence = TroubleCode.SETTINGS, _TLS_NOT_ACCEPTED
            case aiohttp.ClientConnectionError() | TimeoutError():
                code, sentence = TroubleCode.NO_ANSWER, NO_ANSWER
            case _:
                code, sentence = TroubleCode.NOT_THIS_SERVICE, _NOT_MUSIC_ASSISTANT
        self._failed(code, told_of(self.address, sentence))

    async def _listen(self, session: aiohttp.ClientSession) -> None:
        """Returns when the connection ends."""
        server_time = await self._check_server(session)
        async with asyncio.timeout(ANSWER_TIMEOUT):
            websocket = await session.ws_connect(
                self._url / "ws",
                heartbeat=HEARTBEAT,
                timeout=aiohttp.ClientWSTimeout(ws_close=1),
            )
        self._speakers.connected(server_time)
        self._websocket = websocket
        try:
            async with websocket, asyncio.timeout(ANSWER_TIMEOUT) as login:
                await _ask(websocket, _Asked.LOGIN, "auth", token=self.config.token)
                async for message in websocket:
                    if message.type is aiohttp.WSMsgType.TEXT:
                        await self._hear(websocket, message.data)
                    if self.status == Status.CONNECTED:
                        login.reschedule(None)  # no limit from here on
        finally:
            self._speakers.clear()

    async def _control(self, action: PlayerAction, player_id: str) -> None:
        # Without a connection no song is shown, so nobody can ask for one.
        if self._websocket is not None:
            await _ask(
                self._websocket,
                _Asked.CONTROL,
                f"players/cmd/{action}",
                player_id=player_id,
            )

    async def _check_server(self, session: aiohttp.ClientSession) -> float:
        """The time by the server's clock. Raises when it is no Music Assistant that
        LedFx can work with: only one gets the token."""
        async with session.get(
            self._url / "info",
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=ANSWER_TIMEOUT),
        ) as response:
            try:
                info = _ServerInfo.model_validate_json(await response.read())
                date = response.headers.get("Date")
                server_time = (
                    time.time()
                    if date is None
                    else parsedate_to_datetime(date).timestamp()
                )
            except ValueError:  # a ValidationError is one
                raise _NotMusicAssistant from None
        if info.schema_version < _OLDEST_SCHEMA:
            raise _TooOld
        return server_time

    async def _hear(
        self, websocket: aiohttp.ClientWebSocketResponse, text: str
    ) -> None:
        try:
            message = _Message.model_validate_json(text)
            match message:
                case _Message(message_id=_Asked.LOGIN, error_code=None):
                    await _ask(websocket, _Asked.PLAYERS, "players/all")
                case _Message(message_id=_Asked.PLAYERS, result=list() as players):
                    self._speakers.hear_all(map(Player.model_validate, players))
                    self._show_connected(True)
                case _Message(message_id=_Asked.LOGIN, error_code=code) if (
                    code in _LOGIN_ERRORS
                ):
                    raise _TokenNotAccepted
                case _Message(message_id=_Asked.LOGIN | _Asked.PLAYERS):
                    raise _NotMusicAssistant
                case _Message(message_id=_Asked.CONTROL, error_code=int() as code):
                    _LOGGER.warning("A speaker of %s refused: %s", self.log_name, code)
                case _Message(event="player_added" | "player_updated"):
                    self._speakers.hear(Player.model_validate(message.data))
                case _Message(event="player_removed", object_id=str() as player_id):
                    self._speakers.forget(player_id)
        except ValidationError as error:
            _LOGGER.warning(
                "Music Assistant sent a message that LedFx can't read: %s",
                error.errors(include_input=False, include_url=False),
            )


async def _ask(
    websocket: aiohttp.ClientWebSocketResponse,
    message_id: _Asked,
    command: str,
    **args: str,
) -> None:
    await websocket.send_json(
        {"message_id": message_id, "command": command, "args": args}
    )
