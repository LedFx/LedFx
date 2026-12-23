"""Notices that PipeWire, the sound server of most Linux desktops, restarted.

A restart leaves LedFx's PortAudio stream open, but it hears nothing any more
and reports no error. About half a minute later PortAudio starts to fail and
retry without a pause, and uses up all memory (#1712); from then on the stream
can't be closed either. The quiet alone doesn't tell: a stream that nobody has
linked to a source is quiet too, and well.

So LedFx keeps a connection of its own to PipeWire. It sends nothing on it, and
it ends when PipeWire does.
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable

from typing_extensions import override

_LOGGER = logging.getLogger(__name__)

# How long until the next try to connect.
RETRY_SECONDS = 1.0
# A PipeWire that is stopping still accepts connections. One that lasts this
# long is a PipeWire that is back, with time to have listed its devices.
SETTLE_SECONDS = 2.0
# Without PipeWire back after this long, the dead stream is closed anyway, well
# before PortAudio starts to use up the memory.
LONGEST_WAIT_SECONDS = 10.0


def pipewire_socket() -> str:
    """Where PipeWire's own clients look for it."""
    directory = (
        os.environ.get("PIPEWIRE_RUNTIME_DIR")
        or os.environ.get("XDG_RUNTIME_DIR")
        or ""
    )
    # PIPEWIRE_REMOTE can be a whole path, which join takes as it is.
    return os.path.join(directory, os.environ.get("PIPEWIRE_REMOTE") or "pipewire-0")


class _Connection(asyncio.Protocol):
    """A connection to PipeWire. Whatever PipeWire sends is dropped."""

    def __init__(self) -> None:
        self._transport: asyncio.BaseTransport | None = None
        self._ended = asyncio.Event()

    @override
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport

    @override
    def connection_lost(self, exc: Exception | None) -> None:
        self._ended.set()

    async def wait_for_end(self) -> None:
        await self._ended.wait()

    async def lasts(self, seconds: float) -> bool:
        """Wait this long, or until it ends. Whether it is still there."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._ended.wait(), seconds)
        return not self._ended.is_set()

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()


class PipeWireWatch:
    """Calls on_restart on the loop each time PipeWire has restarted, and also
    when it has stopped and is not back in time."""

    def __init__(self, socket: str, on_restart: Callable[[], object]) -> None:
        self._socket = socket
        self._on_restart = on_restart
        self._connection: _Connection | None = None
        self._watching: asyncio.Task[None] | None = None
        # Whether PipeWire has stopped, until it is back and on_restart has been
        # called. Safe to read from any thread.
        self.is_away = False

    def start(self) -> None:
        """Loop only. Without a PipeWire there is nothing to watch."""
        if not os.path.exists(self._socket):
            _LOGGER.debug("There is no PipeWire at %s to watch", self._socket)
            return
        self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watching is None:
            return
        self._watching.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._watching
        self._watching = None
        self.is_away = False
        if self._connection is not None:
            self._connection.close()

    async def _watch(self) -> None:
        # LedFx may have opened its stream already. So the first connection
        # counts at once, and so does a first try that fails.
        connection = await self._try_to_connect()
        while True:
            if connection is not None:
                self.is_away = False
                await connection.wait_for_end()
            self.is_away = True
            _LOGGER.warning(
                "PipeWire stopped. LedFx opens its audio input again when it is back."
            )
            connecting = asyncio.create_task(self._connect())
            try:
                await asyncio.wait({connecting}, timeout=LONGEST_WAIT_SECONDS)
                if not connecting.done():
                    self._tell()
                connection = await connecting
            finally:
                connecting.cancel()
            self._tell()

    def _tell(self) -> None:
        try:
            self._on_restart()
        except Exception:
            _LOGGER.exception("LedFx could not open its audio input again")

    async def _connect(self) -> _Connection:
        """A connection to PipeWire that has lasted SETTLE_SECONDS, however long
        that takes."""
        while True:
            connection = await self._try_to_connect()
            if connection is not None and await connection.lasts(SETTLE_SECONDS):
                return connection
            await asyncio.sleep(RETRY_SECONDS)

    async def _try_to_connect(self) -> _Connection | None:
        loop = asyncio.get_running_loop()
        try:
            _transport, self._connection = await loop.create_unix_connection(
                _Connection, self._socket
            )
        except OSError as err:
            _LOGGER.debug("PipeWire doesn't answer at %s: %s", self._socket, err)
            return None
        return self._connection
