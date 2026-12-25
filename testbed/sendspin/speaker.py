"""A speaker that makes no sound, and has a volume and a mute button. Music Assistant's own
demo speakers have neither.
"""

import asyncio
import contextlib
import sys

import aiohttp
from aiosendspin.client import SendspinClient
from aiosendspin.models.core import ServerCommandPayload
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, PlayerCommand, Roles
from aiosendspin.noise import Identity
from aiosendspin.noise.trust_store import (
    ClientPairingConfig,
    InMemoryClientPairingStore,
)

FORMAT = SupportedAudioFormat(
    codec=AudioCodec.PCM, channels=2, sample_rate=48000, bit_depth=16
)
GONE = (aiohttp.ClientError, OSError, RuntimeError)
# The same after a restart, so that it stays the same speaker.
IDENTITY = Identity.from_private_bytes(b"a speaker for LedFx's test bed..")


async def main(name: str, server_url: str) -> None:
    store = InMemoryClientPairingStore()
    await store.store_pairing_config(ClientPairingConfig(unpaired_access_enabled=True))
    volume, muted = 50, False
    speaker = SendspinClient(
        IDENTITY,
        name,
        [Roles.PLAYER],
        pairing_store=store,
        player_support=ClientHelloPlayerSupport(
            supported_formats=[FORMAT],
            buffer_capacity=1024 * 1024,
            supported_commands=[PlayerCommand.VOLUME, PlayerCommand.MUTE],
        ),
        initial_volume=volume,
        initial_muted=muted,
    )
    commands: asyncio.Queue[ServerCommandPayload] = asyncio.Queue()
    speaker.add_server_command_listener(commands.put_nowait)

    async def tell() -> None:
        # Without a connection it waits: the next one starts with this.
        with contextlib.suppress(*GONE):
            await speaker.send_player_state(available=True, volume=volume, muted=muted)

    async def obey() -> None:
        nonlocal volume, muted
        while True:
            player = (await commands.get()).player
            if player is None:
                continue
            if player.volume is not None:
                volume = player.volume
            if player.mute is not None:
                muted = player.mute
            await tell()

    obeying = asyncio.create_task(obey())
    gone = asyncio.Event()
    speaker.add_disconnect_listener(gone.set)
    while not obeying.done():
        gone.clear()
        try:
            await speaker.connect(server_url)
        except GONE as error:
            print(f"Not connected: {error}", flush=True)
        else:
            print("Connected", flush=True)
            await tell()
            await gone.wait()
        await asyncio.sleep(1)
    await obeying  # raises why it ended


asyncio.run(main(*sys.argv[1:]))
