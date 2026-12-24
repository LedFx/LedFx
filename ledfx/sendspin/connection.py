"""The connection of a Sendspin stream to its server."""

from aiosendspin.client import SendspinClient
from aiosendspin.models import AudioCodec, PlayerCommand, Roles
from aiosendspin.models.artwork import ArtworkChannel, ArtworkStatePayload
from aiosendspin.models.core import DeviceInfo
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import ArtworkSource, PictureFormat
from aiosendspin.noise import ClientPairingStore, Identity

from ledfx import flac
from ledfx.consts import PROJECT_VERSION
from ledfx.sendspin.config import BUFFER_CAPACITY, MANUFACTURER, PRODUCT_NAME


def new_client(
    client_name: str,
    sample_rate: int,
    identity: Identity,
    pairing_store: ClientPairingStore,
) -> SendspinClient:
    """A client that tells the server what LedFx can play."""
    # Build supported format list — prefer FLAC (lower bandwidth)
    # then fall back to PCM. Server picks the first mutually supported.
    # Request mono since LedFx downmixes to mono anyway.
    supported_formats: list[SupportedAudioFormat] = []
    if flac.FLAC_AVAILABLE:
        supported_formats.append(
            SupportedAudioFormat(
                codec=AudioCodec.FLAC,
                channels=1,
                sample_rate=sample_rate,
                bit_depth=16,
            ),
        )
    supported_formats.append(
        SupportedAudioFormat(
            codec=AudioCodec.PCM,
            channels=1,
            sample_rate=sample_rate,
            bit_depth=16,
        ),
    )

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
        state_supported_commands=[PlayerCommand.VOLUME, PlayerCommand.MUTE],
    )
