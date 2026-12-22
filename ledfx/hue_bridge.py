"""Which Hue bridge answers at an address, and whether it takes a login."""

import asyncio
import hashlib
import json
import re
import ssl
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass

import aiohttp
import requests
from requests.adapters import HTTPAdapter
from typing_extensions import override

from ledfx.trouble import TroubleCode

# Seconds for one question, with its connection.
TIMEOUT_S = 5.0
_BRIDGE_ID = re.compile(r"[0-9a-f]{16}")
# The answer that is read has some hundred bytes.
_MOST_BYTES = 64 * 1024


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
def connected_only_to(certificate: str) -> Iterator[requests.Session]:
    """For blocking requests. It raises a requests.RequestException before it sends
    anything to one with another certificate."""
    with requests.Session() as session:
        # A proxy of the system would answer with a certificate of its own.
        session.trust_env = False
        session.mount("https://", _OnlyTo(certificate))
        yield session


class HubTrouble(Exception):
    """A hub can't be used now: a sentence for people, and its kind."""

    def __init__(self, reason: str, code: TroubleCode) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


@dataclass(frozen=True)
class BridgeIdentity:
    """How a bridge is known again. Everybody can read and announce its id, but
    only the bridge has the key of its certificate."""

    # 16 hexadecimal digits, in lower case.
    bridge_id: str
    # The SHA-256 of its certificate, in hexadecimal digits.
    certificate: str


async def identity_at(address: str, port: int) -> BridgeIdentity:
    """Who answers at address. No login is sent. Raises HubTrouble."""
    with _told_as_trouble():
        async with asyncio.timeout(TIMEOUT_S):
            certificate = await _certificate_at(address, port)
            async with _ask(address, port, "/api/config", certificate) as answer:
                text = await _read(answer)
    return BridgeIdentity(_bridge_id_in(text), certificate)


async def takes_login(
    address: str, port: int, *, username: str, certificate: str
) -> bool:
    """Whether the bridge with this certificate accepts username, which nobody
    else gets to see. Raises HubTrouble."""
    with _told_as_trouble():
        async with (
            asyncio.timeout(TIMEOUT_S),
            _ask(address, port, "/auth/v1", certificate, username) as answer,
        ):
            if answer.status in (200, 401, 403):
                return answer.status == 200
    raise HubTrouble("It answers, but with an error", TroubleCode.OTHER)


@contextmanager
def _told_as_trouble() -> Iterator[None]:
    try:
        yield
    except aiohttp.ServerFingerprintMismatch as error:
        raise HubTrouble(
            "Another device answers at its address", TroubleCode.NOT_THIS_SERVICE
        ) from error
    except (TimeoutError, OSError, aiohttp.ClientError) as error:
        raise HubTrouble(
            "Nothing answers at its address", TroubleCode.NO_ANSWER
        ) from error


@asynccontextmanager
async def _ask(
    address: str, port: int, path: str, certificate: str, username: str | None = None
) -> AsyncIterator[aiohttp.ClientResponse]:
    """The answer of whoever has the certificate. Anybody else gets no request."""
    headers: dict[str, str] = (
        {} if username is None else {"hue-application-key": username}
    )
    async with (
        aiohttp.ClientSession() as session,
        session.get(
            f"https://{address}:{port}{path}",
            headers=headers,
            ssl=aiohttp.Fingerprint(bytes.fromhex(certificate)),
            allow_redirects=False,
        ) as answer,
    ):
        yield answer


async def _read(answer: aiohttp.ClientResponse) -> bytes:
    """The whole answer, which can come in pieces."""
    text = b""
    async for piece in answer.content.iter_any():
        text += piece
        if len(text) > _MOST_BYTES:
            raise HubTrouble("It is not a Hue bridge", TroubleCode.NOT_THIS_SERVICE)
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
        raise HubTrouble("It is not a Hue bridge", TroubleCode.NOT_THIS_SERVICE)
    return hashlib.sha256(certificate).hexdigest()


def _bridge_id_in(text: bytes) -> str:
    try:
        config: object = json.loads(text)
    except ValueError:
        config = None
    bridge_id = config.get("bridgeid") if isinstance(config, dict) else None
    if not isinstance(bridge_id, str) or not _BRIDGE_ID.fullmatch(bridge_id.lower()):
        raise HubTrouble("It is not a Hue bridge", TroubleCode.NOT_THIS_SERVICE)
    return bridge_id.lower()
