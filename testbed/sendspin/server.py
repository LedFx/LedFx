"""A Sendspin server that plays a file to every client, over and over.

Sendspin's own "sendspin serve" would do, but its newest version (9.1.0) has aiosendspin
10.2, and LedFx needs a server with 11 or newer.
"""

import asyncio
import sys

import av
from aiosendspin.noise import Identity, InMemoryServerPairingStore
from aiosendspin.server.audio import AudioFormat
from aiosendspin.server.server import (
    ClientConnectedEvent,
    ClientDisconnectedEvent,
    SendspinEvent,
    SendspinServer,
)

MUSIC = AudioFormat(sample_rate=48000, bit_depth=16, channels=2)
BYTES_IN_A_TENTH = 48000 // 10 * 2 * 2
SENT_AHEAD_US = 2_000_000


def music_in(path: str) -> bytes:
    resampler = av.AudioResampler(format="s16", layout="stereo", rate=48000)
    with av.open(path) as file:
        return b"".join(
            bytes(part.planes[0])[: part.samples * 4]
            for frame in file.decode(audio=0)
            for part in resampler.resample(frame)
        )


async def play(server: SendspinServer, client_id: str, music: bytes) -> None:
    await server.approve_unpaired(client_id)
    stream = server.get_or_create_client(client_id).group.start_stream()
    while True:
        for start in range(0, len(music), BYTES_IN_A_TENTH):
            stream.prepare_audio(music[start : start + BYTES_IN_A_TENTH], MUSIC)
            await stream.commit_audio()
            await stream.sleep_to_limit_buffer(SENT_AHEAD_US)


async def main(name: str, path: str) -> None:
    loop = asyncio.get_running_loop()
    music = music_in(path)
    server = SendspinServer(
        loop, Identity.generate(), name, pairing_store=InMemoryServerPairingStore()
    )
    playing: dict[str, asyncio.Task[None]] = {}

    def on_event(_server: SendspinServer, event: SendspinEvent) -> None:
        if not isinstance(event, ClientConnectedEvent | ClientDisconnectedEvent):
            return
        if before := playing.pop(event.client_id, None):
            before.cancel()
        if isinstance(event, ClientConnectedEvent):
            playing[event.client_id] = loop.create_task(
                play(server, event.client_id, music)
            )

    server.add_event_listener(on_event)
    await server.start_server(discover_clients=False)
    await asyncio.Event().wait()


asyncio.run(main(*sys.argv[1:]))
