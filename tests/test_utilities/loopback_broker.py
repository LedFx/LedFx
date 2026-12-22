"""A stand-in for an MQTT broker, on this machine's loopback only."""

import asyncio
import ssl

CONNECT = 1
CONNACK = 0x20
ACCEPTED = 0
SERVER_UNAVAILABLE = 3
BAD_LOGIN = 4
NOT_AUTHORISED = 5


class LoopbackBroker:
    """Answers each CONNECT, and reads whatever else a client sends."""

    def __init__(
        self, answer: int = ACCEPTED, ssl_context: ssl.SSLContext | None = None
    ) -> None:
        self._answer = answer
        self._ssl_context = ssl_context
        self._server: asyncio.Server | None = None
        self._connections: list[asyncio.StreamWriter] = []
        # How many clients have connected, including those since dropped.
        self.connections_seen = 0
        # Cleared, a CONNECT waits for its answer.
        self.answers = asyncio.Event()
        self.answers.set()
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._serve, "127.0.0.1", 0, ssl=self._ssl_context
        )
        self.port = self._server.sockets[0].getsockname()[1]

    def stop(self) -> None:
        if self._server is not None:
            self._server.close()
        self.answers.set()
        self.drop_connections()

    def has_connections(self) -> bool:
        return bool(self._connections)

    def drop_connections(self) -> None:
        for connection in self._connections:
            connection.close()
        self._connections.clear()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections_seen += 1
        self._connections.append(writer)
        try:
            while True:
                if await _packet_type(reader) == CONNECT:
                    await self.answers.wait()
                    writer.write(bytes([CONNACK, 2, 0, self._answer]))
                    await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass  # the client or the test closed the connection
        finally:
            writer.close()


async def _packet_type(reader: asyncio.StreamReader) -> int:
    """Read one packet, and return its type."""
    [first] = await reader.readexactly(1)
    length, shift = 0, 0
    while True:
        [part] = await reader.readexactly(1)
        length |= (part & 0x7F) << shift
        shift += 7
        if not part & 0x80:
            break
    await reader.readexactly(length)
    return first >> 4
