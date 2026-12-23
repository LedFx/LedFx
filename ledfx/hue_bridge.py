"""Which Hue bridge answers at an address, and whether it takes a login."""

import asyncio
import hashlib
import json
import logging
import re
import ssl
from collections.abc import AsyncGenerator, Generator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address
from typing import Literal

import aiohttp
import requests
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from requests.adapters import HTTPAdapter
from typing_extensions import override

from ledfx.configuration.models import HubLogin
from ledfx.devices.addresses import Host, address_not_found, address_text, look_up
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.messages import Message, Told
from ledfx.names import reported_name
from ledfx.trouble import NO_ANSWER, TroubleCode

_LOGGER = logging.getLogger(__name__)

# Seconds for one question, with its connection.
TIMEOUT_S = 5.0
# On a hub, and on the devices behind it.
ANOTHER_BRIDGE = Message(
    "hue_bridge_is_another",
    "This is another bridge than before, or it was reset. Press its button to pair "
    "again.",
)
HUE_BUTTON_NOT_PRESSED = Message(
    "hue_button_not_pressed",
    "Nobody has pressed the button of the Hue bridge yet. Press the round button on "
    "top of it, then try again.",
)
_BRIDGE_ID = re.compile(r"[0-9a-f]{16}")
# The answer that is read has some hundred bytes.
_MOST_BYTES = 64 * 1024
# Of its areas, with the place of each light in them.
_MOST_BYTES_OF_AREAS = 4 * 1024 * 1024
# The type of error that a bridge answers until somebody presses its button.
_BUTTON_NOT_PRESSED = 101


class _NewLogin(BaseModel):
    username: str = Field(min_length=1)
    clientkey: str = Field(min_length=1)


class _BridgeError(BaseModel):
    type: int


class _PairingReply(BaseModel):
    success: _NewLogin | None = None
    error: _BridgeError | None = None


_PAIRING_REPLIES = TypeAdapter(list[_PairingReply])


class _AreaMetadata(BaseModel):
    name: str


class _AreaLocations(BaseModel):
    service_locations: list[object]


class _AreaReply(BaseModel):
    id: str = Field(min_length=1)
    metadata: _AreaMetadata
    locations: _AreaLocations
    channels: list[object]
    status: str


class _AreasReply(BaseModel):
    data: list[object]


class _OnlyTo(HTTPAdapter):
    """Connects to nobody but the one with this certificate."""

    def __init__(self, certificate: str) -> None:
        self._certificate = certificate
        super().__init__()

    @override
    def init_poolmanager(
        self, connections: int, maxsize: int, block: bool = False, **settings: object
    ) -> None:
        super().init_poolmanager(
            connections,
            maxsize,
            block,
            assert_fingerprint=self._certificate,
            **settings,
        )


@contextmanager
def connected_only_to(certificate: str) -> Generator[requests.Session, None, None]:
    """For blocking requests. It raises a requests.RequestException before it sends
    anything to one with another certificate."""
    with requests.Session() as session:
        # A proxy of the system would answer with a certificate of its own.
        session.trust_env = False
        session.mount("https://", _OnlyTo(certificate))
        yield session


class HubTrouble(Exception):
    """A hub can't be used now: a sentence for people, and its kind."""

    def __init__(self, told: Told, code: TroubleCode) -> None:
        super().__init__(str(told))
        self.told = told
        self.code = code


@dataclass(frozen=True)
class BridgeIdentity:
    """How a bridge is known again. Everybody can read and announce its id, but
    only the bridge has the key of its certificate."""

    # 16 hexadecimal digits, in lower case.
    bridge_id: str
    # The SHA-256 of its certificate, in hexadecimal digits.
    certificate: str
    # What people called it in the Hue app, fit to show, or "". It says nothing about
    # which bridge it is: another one can have the same.
    name: str = field(default="", compare=False)


async def looked_up(host: str) -> str:
    """The address of a host. Raises HubTrouble. Loop only."""
    try:
        return address_text(await look_up(host))
    except OutputNotReady as error:
        raise HubTrouble(address_not_found(host), TroubleCode.UNKNOWN_HOST) from error


async def identity_at(address: str, port: int) -> BridgeIdentity:
    """Who answers at address. No login is sent. Raises HubTrouble."""
    with _told_as_trouble(address):
        async with asyncio.timeout(TIMEOUT_S):
            certificate = await _certificate_at(address, port)
            async with _ask(address, port, certificate, "GET", "/api/config") as answer:
                text = await _read(answer)
    return _identity_in(text, certificate, address)


@dataclass(frozen=True)
class BridgeAccess:
    """Where a bridge is, how it is known again, and the login that it made.

    These belong together: a login that goes to another address, or to whoever is
    there now, is in the wrong hands. So every request with a login takes one of
    these, whole. Only two places make one, each from what is stored together:
    HueDevice._access for the bridge that a device is behind, and HubManager._ask for
    a hub that it checks. Nothing takes one apart, and nothing changes a part of one:
    where the bridge has moved, or made another login, take the access of now."""

    # What was entered or found: a name, or an address.
    host: Host
    # What host was looked up as. Requests go to this, never to a name: it would be
    # looked up again, in a thread that LedFx's exit waits for.
    address: IPv4Address
    # Of the bridge, which alone gets the requests. None while LedFx doesn't know
    # which bridge it is: then whoever is at address gets them.
    certificate: str | None
    username: str | None = field(repr=False)
    clientkey: str | None = field(repr=False)
    # Whom the bridge takes the login for: the identity of a stream.
    application_id: str | None = field(repr=False)

    def without_login(self) -> "BridgeAccess":
        """To ask the same bridge for a new one."""
        return replace(self, username=None, clientkey=None, application_id=None)


async def takes_login(access: BridgeAccess, port: int) -> bool:
    """Whether the bridge accepts the login, which nobody else gets to see. Raises
    HubTrouble."""
    if access.certificate is None or access.username is None:
        raise ValueError("Only a known bridge is asked about a login")
    address, certificate = address_text(access.address), access.certificate
    with _told_as_trouble(address):
        async with (
            asyncio.timeout(TIMEOUT_S),
            _ask(
                address, port, certificate, "GET", "/auth/v1", username=access.username
            ) as answer,
        ):
            if answer.status in (200, 401, 403):
                return answer.status == 200
    raise HubTrouble(
        Message(
            "hue_bridge_answers_error", "The Hue bridge answers, but with an error."
        ),
        TroubleCode.OTHER,
    )


@dataclass(frozen=True)
class Area:
    """An entertainment area of a bridge, made in the Hue app."""

    id: str
    name: str
    light_count: int
    # A light can have several, each with a colour of its own: a gradient strip.
    channel_count: int
    # Whether an app streams to it now, LedFx or another one.
    is_active: bool


async def areas_of(access: BridgeAccess, port: int) -> list[Area]:
    """The entertainment areas of a known bridge. Raises HubTrouble."""
    if access.certificate is None or access.username is None:
        raise ValueError("Only a known bridge is asked for its areas")
    address, certificate = address_text(access.address), access.certificate
    path = "/clip/v2/resource/entertainment_configuration"
    with _told_as_trouble(address):
        async with (
            asyncio.timeout(TIMEOUT_S),
            _ask(
                address, port, certificate, "GET", path, username=access.username
            ) as answer,
        ):
            if answer.status in (401, 403):
                raise not_accepted()
            text = await _read(answer, at_most=_MOST_BYTES_OF_AREAS)
    try:
        areas = _AreasReply.model_validate_json(text).data
    except ValueError as error:
        raise HubTrouble(
            Message(
                "hue_areas_not_readable",
                "LedFx can't read the entertainment areas of the Hue bridge.",
            ),
            TroubleCode.OTHER,
        ) from error
    return [area for area in map(_area_from, areas) if area is not None]


def _area_from(reply: object) -> Area | None:
    """None for one that can't be read: the others can be used."""
    try:
        area = _AreaReply.model_validate(reply)
    except ValidationError as error:
        wrong = [".".join(map(str, each["loc"])) for each in error.errors()]
        _LOGGER.warning(
            "Left out an entertainment area of a Hue bridge: can't read its %s",
            ", ".join(wrong) or "answer",
        )
        return None
    return Area(
        id=area.id,
        name=area.metadata.name,
        light_count=len(area.locations.service_locations),
        channel_count=len(area.channels),
        is_active=area.status == "active",
    )


def not_accepted() -> HubTrouble:
    return HubTrouble(
        Message(
            "hue_pairing_lost", "The Hue bridge no longer accepts LedFx. Pair it again."
        ),
        TroubleCode.WRONG_LOGIN,
    )


async def new_login(address: str, port: int, *, certificate: str) -> HubLogin | None:
    """The login that the bridge with this certificate makes for LedFx, or None as
    long as nobody has pressed its button. Raises HubTrouble."""
    body = {"devicetype": "LedFx#LedFx", "generateclientkey": True}
    with _told_as_trouble(address):
        async with (
            asyncio.timeout(TIMEOUT_S),
            _ask(address, port, certificate, "POST", "/api", body=body) as answer,
        ):
            text = await _read(answer)
    try:
        (reply,) = _PAIRING_REPLIES.validate_json(text)
    except ValueError:  # its text can hold the login
        reply = None
    if reply is not None and reply.success is not None:
        return HubLogin(
            username=reply.success.username, clientkey=reply.success.clientkey
        )
    error = None if reply is None else reply.error
    if error is not None and error.type == _BUTTON_NOT_PRESSED:
        return None
    raise HubTrouble(
        Message("hue_pairing_refused", "The Hue bridge refused to pair with LedFx."),
        TroubleCode.REFUSED,
    )


@contextmanager
def _told_as_trouble(address: str) -> Generator[None, None, None]:
    try:
        yield
    except aiohttp.ServerFingerprintMismatch as error:
        raise HubTrouble(
            Message(
                "address_has_another_device",
                "Another device answers at {address}.",
                address=address,
            ),
            TroubleCode.NOT_THIS_SERVICE,
        ) from error
    except (TimeoutError, OSError, aiohttp.ClientError) as error:
        raise HubTrouble(NO_ANSWER(address=address), TroubleCode.NO_ANSWER) from error


@asynccontextmanager
async def _ask(
    address: str,
    port: int,
    certificate: str,
    method: Literal["GET", "POST"],
    path: str,
    *,
    username: str | None = None,
    body: Mapping[str, object] | None = None,
) -> AsyncGenerator[aiohttp.ClientResponse, None]:
    """The answer of whoever has the certificate. Anybody else gets no request."""
    headers: dict[str, str] = (
        {} if username is None else {"hue-application-key": username}
    )
    async with (
        aiohttp.ClientSession() as session,
        session.request(
            method,
            f"https://{address}:{port}{path}",
            headers=headers,
            json=body,
            ssl=aiohttp.Fingerprint(bytes.fromhex(certificate)),
            allow_redirects=False,
        ) as answer,
    ):
        yield answer


def _not_a_bridge(address: str) -> HubTrouble:
    return HubTrouble(
        Message(
            "hue_bridge_not_at_address",
            "There is no Hue bridge at {address}.",
            address=address,
        ),
        TroubleCode.NOT_THIS_SERVICE,
    )


async def _read(answer: aiohttp.ClientResponse, *, at_most: int | None = None) -> bytes:
    """The whole answer, which can come in pieces."""
    at_most = _MOST_BYTES if at_most is None else at_most
    text = b""
    async for piece in answer.content.iter_any():
        text += piece
        if len(text) > at_most:
            raise _not_a_bridge(str(answer.url.host))
    return text


async def _certificate_at(address: str, port: int) -> str:
    # A bridge's certificate is its own, so nothing vouches for it: it is taken
    # as it is, and only compared.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    _reader, writer = await asyncio.open_connection(address, port, ssl=context)
    try:
        secured = writer.get_extra_info("ssl_object")
        certificate = secured.getpeercert(binary_form=True)
    finally:
        writer.close()
    if not certificate:
        raise _not_a_bridge(address)
    return hashlib.sha256(certificate).hexdigest()


def _identity_in(text: bytes, certificate: str, address: str) -> BridgeIdentity:
    try:
        answer: object = json.loads(text)
    except ValueError:
        answer = None
    config = answer if isinstance(answer, dict) else {}
    bridge_id, name = config.get("bridgeid"), config.get("name")
    if not isinstance(bridge_id, str) or not _BRIDGE_ID.fullmatch(bridge_id.lower()):
        raise _not_a_bridge(address)
    # Without what can't be seen, or turns the text around it.
    seen = "".join(filter(str.isprintable, name)) if isinstance(name, str) else ""
    return BridgeIdentity(
        bridge_id.lower(), certificate, reported_name(seen, otherwise="")
    )
