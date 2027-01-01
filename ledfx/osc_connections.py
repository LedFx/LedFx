"""The TCP connections that send OSC to LedFx.

Anybody on the network can open one, so there is a limit on how many there are, and on
what each can keep waiting here. Each that has much to say gets its share of what LedFx
reads, and what the others leave over, so that none keeps the others waiting. Nothing is
ever sent to them."""

import asyncio
import logging
import math
import socket
import time
from collections.abc import Callable

from ledfx.osc_messages import BadFrame, Frames

_LOGGER = logging.getLogger(__name__)

MAX_A_SECOND = 2000  # messages, over UDP and over TCP each
# Reading takes longer the larger a packet is: for each that many bytes it counts as one
# message more. A fader has about 20.
_BYTES_OF_A_MESSAGE = 128
# A connection that sent something within that many seconds gets a share.
_BUSY_FOR = 2.0
MAX_CONNECTIONS = 32
PAUSE_AFTER_A_NEW_ONE = 0.1  # seconds: at most 10 a second
# When the system gives no connection that often in a row, something is wrong. It may pass,
# as when LedFx has as many files open as it may.
_ERRORS_UNTIL_IN_TROUBLE = 10
PAUSE_WHEN_IN_TROUBLE = 1.0  # seconds
TIME_FOR_A_PACKET = 10.0  # seconds from its first byte to its last
# Who sends more than LedFx reads is behind, and further all the time. After this many
# seconds LedFx hangs up: else it would go on with what is waiting on the other side for
# many minutes, also when the program there is gone.
TIME_TO_CATCH_UP = 5.0
CAUGHT_UP_AFTER = 2.0  # seconds without having to wait
PAUSE_AFTER_READING = (
    1 / 100
)  # seconds, as GATHER_FOR in ledfx.integrations.osc_control
_READ_AT_ONCE = 4096  # bytes
# Bytes that the system keeps of a connection until LedFx reads them. By itself it can keep
# megabytes, and LedFx would be that far behind a program that sends too much.
_UNREAD = 16_384

# A computer that is gone says nothing, as a desk that nobody touches does. After a
# minute the system asks it, and after four questions without an answer it is gone.
_KEEPALIVE = {
    "TCP_KEEPIDLE": 60,
    "TCP_KEEPALIVE": 60,  # what macOS calls it
    "TCP_KEEPINTVL": 15,
    "TCP_KEEPCNT": 4,
}


class TooMuch(Exception):
    """A TCP connection that sent more than LedFx reads, for too long."""


class Allowance:
    """How much more LedFx reads in this second."""

    def __init__(self, together: "Allowance | None" = None) -> None:
        """What is read counts for together too."""
        self._since = -math.inf
        self._read = 0
        self._together = together

    def is_used_up(self, most: int | None = None) -> bool:
        """most: messages a second, if not MAX_A_SECOND."""
        self._begin_the_next_second()
        return self._read >= (MAX_A_SECOND if most is None else most)

    def use(self, messages: int, size: int) -> None:
        """A packet of so many bytes was read."""
        self._begin_the_next_second()
        self._read += max(1, messages, size // _BYTES_OF_A_MESSAGE)
        if self._together is not None:
            self._together.use(messages, size)

    def _begin_the_next_second(self) -> None:
        now = time.monotonic()
        if now - self._since >= 1:
            self._since = now
            self._read = 0


class _Connection:
    def __init__(self, sock: socket.socket, together: Allowance) -> None:
        self.sock = sock
        self.frames = Frames()
        self.allowance = Allowance(together)
        self.has_sent_osc = False
        self.heard_at = time.monotonic()
        self.waited_at = self.behind_since = -math.inf


class OscConnections:
    """Those to one port."""

    def __init__(
        self,
        sock: socket.socket,
        read: Callable[[bytes, Allowance], bool],
        on_hang_up: Callable[[BadFrame | TooMuch], None],
        on_trouble: Callable[[OSError | None], None],
    ) -> None:
        """sock listens, see open_tcp_port. read gets each packet, takes it from the
        allowance of its connection, and says whether it was OSC. on_hang_up hears why
        LedFx hung up. on_trouble hears that no connection can be taken, which is tried
        again, and None once that is over."""
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _UNREAD)  # of each
        self._sock = sock
        self._read = read
        self._on_hang_up = on_hang_up
        self._on_trouble = on_trouble
        self._open: dict[_Connection, asyncio.Task[None]] = {}
        self._together = Allowance()

    def __len__(self) -> int:
        return len(self._open)

    async def serve(self) -> None:
        """Take connections, until cancelled."""
        loop = asyncio.get_running_loop()
        errors = 0
        while True:
            is_in_trouble = errors >= _ERRORS_UNTIL_IN_TROUBLE
            sock = None
            try:
                # The system says at once what is wrong. When it says nothing for a
                # while, nobody connects, and the trouble is over.
                async with asyncio.timeout(
                    PAUSE_WHEN_IN_TROUBLE if is_in_trouble else None
                ):
                    sock, _address = await loop.sock_accept(self._sock)
            except TimeoutError:
                pass
            except OSError as error:
                _LOGGER.debug("Could not take a TCP connection: %s", error)
                errors += 1
                if errors == _ERRORS_UNTIL_IN_TROUBLE:
                    self._on_trouble(error)
                await asyncio.sleep(
                    PAUSE_WHEN_IN_TROUBLE if is_in_trouble else PAUSE_AFTER_A_NEW_ONE
                )
                continue
            errors = 0
            if is_in_trouble:
                self._on_trouble(None)
            if sock is not None:
                await self._take(sock)
                await asyncio.sleep(PAUSE_AFTER_A_NEW_ONE)

    async def close(self) -> None:
        """Hang up on all. First end serve."""
        self._sock.close()
        await self._hang_up(*self._open)

    async def _take(self, sock: socket.socket) -> None:
        try:
            sock.setblocking(False)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for name, value in _KEEPALIVE.items():
                if (option := getattr(socket, name, None)) is not None:
                    sock.setsockopt(socket.IPPROTO_TCP, option, value)
        except OSError as error:  # the other side is gone, which macOS says here
            _LOGGER.debug("A new OSC connection ended: %s", error)
            sock.close()
            return
        too_many = (
            [min(self._open, key=lambda one: (one.has_sent_osc, one.heard_at))]
            if len(self._open) >= MAX_CONNECTIONS
            else []
        )
        connection = _Connection(sock, self._together)
        task = asyncio.create_task(self._serve_one(connection))
        self._open[connection] = task
        # Not in the task: one that is cancelled before it starts runs nothing.
        task.add_done_callback(lambda _: self._forget(connection))
        # Last: this can be cancelled while it waits, and close needs to know them all.
        await self._hang_up(*too_many)

    async def _hang_up(self, *connections: _Connection) -> None:
        tasks = [self._open[connection] for connection in connections]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    def _forget(self, connection: _Connection) -> None:
        connection.sock.close()
        del self._open[connection]

    async def _serve_one(self, connection: _Connection) -> None:
        try:
            await self._read_all(connection)
        except (BadFrame, TooMuch) as error:
            self._on_hang_up(error)
        except OSError as error:  # the other side is gone
            _LOGGER.debug("An OSC connection ended: %s", error)

    async def _wait_for_its_turn(self, connection: _Connection) -> None:
        """And the sender waits too. Raises TooMuch."""
        while self._has_to_wait(connection):
            now = time.monotonic()
            if now - connection.waited_at > CAUGHT_UP_AFTER:
                connection.behind_since = now
            connection.waited_at = now
            if now - connection.behind_since > TIME_TO_CATCH_UP:
                raise TooMuch
            await asyncio.sleep(0.05)

    def _has_to_wait(self, connection: _Connection) -> bool:
        """Each has a share that nobody can take away. What all together leave of
        MAX_A_SECOND is for whoever needs more than that."""
        since = time.monotonic() - _BUSY_FOR
        busy = sum(one.heard_at >= since for one in self._open)
        share = MAX_A_SECOND // max(1, busy)
        return connection.allowance.is_used_up(share) and self._together.is_used_up()

    async def _read_all(self, connection: _Connection) -> None:
        """Until the other side hangs up. Raises BadFrame, TooMuch and OSError."""
        loop = asyncio.get_running_loop()
        frames = connection.frames
        packet_ends_by: float | None = None
        while True:
            limit = asyncio.timeout_at(packet_ends_by)
            try:
                async with limit:
                    data = await loop.sock_recv(connection.sock, _READ_AT_ONCE)
            except TimeoutError:
                if limit.expired():
                    raise frames.why_no_end() from None
                raise
            if not data:
                if frames.is_waiting:
                    raise frames.why_no_end()
                return
            connection.heard_at = time.monotonic()
            ended_before = frames.ended
            for packet in frames.take(data):
                await self._wait_for_its_turn(connection)
                connection.heard_at = time.monotonic()
                if self._read(packet, connection.allowance):
                    connection.has_sent_osc = True
            if not frames.is_waiting:
                packet_ends_by = None
            elif packet_ends_by is None or frames.ended > ended_before:  # a new one
                packet_ends_by = loop.time() + TIME_FOR_A_PACKET
            elif loop.time() >= packet_ends_by:  # there was always something to read
                raise frames.why_no_end()
            # Reading doesn't wait while there is something, and the rest of LedFx
            # needs its turn. What comes meanwhile is read together.
            await asyncio.sleep(PAUSE_AFTER_READING)
