"""The connection of a Sendspin stream to its server."""

import asyncio
import logging
from typing import NoReturn

from aiosendspin.client import SendspinClient
from aiosendspin.models import AudioCodec, Roles
from aiosendspin.models.artwork import ArtworkChannel, ArtworkStatePayload
from aiosendspin.models.core import DeviceInfo
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import ArtworkSource, GoodbyeReason, PictureFormat
from aiosendspin.noise import (
    ClientPairingStore,
    HandshakeAbortedError,
    Identity,
    InitRejectedError,
)

from ledfx import flac
from ledfx.consts import PROJECT_VERSION
from ledfx.sendspin.config import BUFFER_CAPACITY, MANUFACTURER, PRODUCT_NAME

_LOGGER = logging.getLogger(__name__)

# A server that is stopping can look like an old one, but not twice in a row.
_ATTEMPTS_BEFORE_TOO_OLD = 2
# aiosendspin gives the server as long to set up the connection, but waits 5 minutes
# for one that takes the call and says nothing.
_CONNECT_TIMEOUT_SECONDS = 30.0


class ServerTooOldError(ConnectionError):
    """The server seems to speak a Sendspin version from before aiosendspin 11."""


class ServerVersionCheck:
    """Whether the server is too old, by how the attempts to connect ended."""

    def __init__(self) -> None:
        self._seemed_too_old = 0  # attempts in a row

    @property
    def too_old(self) -> bool:
        return self._seemed_too_old >= _ATTEMPTS_BEFORE_TOO_OLD

    def attempt_failed(self, error: Exception) -> None:
        if isinstance(error, ServerTooOldError):
            self._seemed_too_old += 1
        elif not self.too_old:
            self._seemed_too_old = 0

    def server_fits(self) -> None:
        self._seemed_too_old = 0


class SendspinConnection:
    """One connection of a client, whose listeners are there already."""

    def __init__(self, client: SendspinClient) -> None:
        self._client = client
        self._ended = asyncio.Event()
        # A server tells the group as soon as a client connects. The client
        # closes the connection over an old server's, without passing it on.
        self._group_told = asyncio.Event()
        client.add_disconnect_listener(self._ended.set)
        client.add_group_update_listener(lambda _group: self._group_told.set())

    async def open(self, server_url: str) -> None:
        """Returns once the server has let LedFx in. That needs nobody to confirm
        anything: a server that asks its user first lets LedFx in without a sound."""
        try:
            async with asyncio.timeout(_CONNECT_TIMEOUT_SECONDS):
                await self._client.connect(server_url)
        except HandshakeAbortedError as error:
            refused = isinstance(error, InitRejectedError)
            timed_out = isinstance(error.__cause__, TimeoutError)
            if refused or timed_out:
                raise
            raise ServerTooOldError(str(error)) from error

    async def wait_until_it_ends(self) -> NoReturn:
        """Raises why it ended."""
        await self._ended.wait()
        if not self._group_told.is_set():
            raise ServerTooOldError("disconnected before the server told its group")
        raise ConnectionError("Sendspin server disconnected")

    async def close(self, reason: GoodbyeReason) -> None:
        try:
            await self._client.disconnect(reason)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            _LOGGER.warning(
                "Sendspin disconnect failed during teardown: %s", e, exc_info=True
            )


def new_client(
    client_name: str,
    sample_rate: int,
    identity: Identity,
    pairing_store: ClientPairingStore,
) -> SendspinClient:
    """A client that tells the server what LedFx can play."""
    # The server takes the first it can send. Plain sound comes first: LedFx has
    # nothing to decode, and one channel, all that LedFx uses, is only 0.8 Mbit/s.
    codecs = [AudioCodec.PCM]
    if flac.FLAC_AVAILABLE:
        codecs.append(AudioCodec.FLAC)
    supported_formats = [
        SupportedAudioFormat(
            codec=codec, channels=1, sample_rate=sample_rate, bit_depth=16
        )
        for codec in codecs
    ]

    player_support = ClientHelloPlayerSupport(
        supported_formats=supported_formats,
        buffer_capacity=BUFFER_CAPACITY,
    )

    return SendspinClient(
        identity=identity,
        client_name=client_name,
        roles=[Roles.PLAYER, Roles.METADATA, Roles.ARTWORK],
        artwork_state=ArtworkStatePayload(
            channels=[
                ArtworkChannel(
                    source=ArtworkSource.ALBUM,
                    format=PictureFormat.JPEG,
                    width=512,
                    height=512,
                )
            ]
        ),
        pairing_store=pairing_store,
        device_info=DeviceInfo(
            product_name=PRODUCT_NAME,
            manufacturer=MANUFACTURER,
            software_version=PROJECT_VERSION,
        ),
        player_support=player_support,
        # LedFx plays no sound, and Music Assistant would count its volume for its
        # group's. With a mute but no volume, its page can't unmute LedFx alone.
        state_supported_commands=[],
    )
