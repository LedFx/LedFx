"""A stand-in for an MQTT broker, on this machine's loopback only."""

import asyncio
import socket
import ssl
import sys
import weakref

CONNECT = 1
PUBLISH = 3
PUBACK = 0x40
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
        # The topics of the PUBLISH packets clients have sent, in order.
        self.published_topics: list[str] = []
        # Whether it confirms messages sent with QoS 1.
        self.confirms = True
        # How many clients it drops at their first message, before it confirms.
        self.drops_at_message = 0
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
            self._server = None
            self._keep_port()
        self.answers.set()
        self.drop_connections()

    def _keep_port(self) -> None:
        """Let nobody else have the port, and answer nobody there. A client that
        connects again would else reach the broker of a test in another process,
        and be accepted."""
        holder = socket.socket()
        weakref.finalize(self, holder.close)
        if sys.platform != "win32":
            # Its connections have only just ended.
            holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", self.port))
        # Two sockets that both have the option can share a port.
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)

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
                first, body = await _read_packet(reader)
                kind, qos = first >> 4, (first >> 1) & 3
                if kind == CONNECT:
                    await self.answers.wait()
                    writer.write(bytes([CONNACK, 2, 0, self._answer]))
                    await writer.drain()
                elif kind == PUBLISH:
                    if self.drops_at_message > 0:
                        self.drops_at_message -= 1
                        break
                    topic_length = int.from_bytes(body[:2], "big")
                    self.published_topics.append(
                        body[2 : 2 + topic_length].decode("utf-8", "replace")
                    )
                    if qos and self.confirms:
                        message_id = body[2 + topic_length : 4 + topic_length]
                        writer.write(bytes([PUBACK, 2]) + message_id)
                        await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass  # the client or the test closed the connection
        finally:
            writer.close()
            if writer in self._connections:
                self._connections.remove(writer)


async def _read_packet(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """Read one packet, and return its first byte and what follows its length."""
    [first] = await reader.readexactly(1)
    length, shift = 0, 0
    while True:
        [part] = await reader.readexactly(1)
        length |= (part & 0x7F) << shift
        shift += 7
        if not part & 0x80:
            break
    return first, await reader.readexactly(length)
