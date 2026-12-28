"""Looks up the addresses of host names without holding up LedFx's exit.

The system can take half a minute to give up on a DNS server that doesn't
answer, and nothing can interrupt it. LedFx's exit waits for the threads of its
executor, so no lookup runs there: each has a daemon thread, which ends by
itself, and whoever waits for the answer can stop waiting.
"""

import asyncio
import functools
import logging
import socket
import sys
import threading
from collections.abc import Generator
from concurrent.futures import CancelledError, Future
from contextlib import contextmanager
from typing import Literal, NamedTuple

from typing_extensions import override

from ledfx.loop_thread import start_on_a_daemon_thread

# What socket.getaddrinfo answers with, once for each address.
AddressInfo = (
    tuple[
        Literal[socket.AddressFamily.AF_INET],
        socket.SocketKind,
        int,
        str,
        tuple[str, int],
    ]
    | tuple[
        Literal[socket.AddressFamily.AF_INET6],
        socket.SocketKind,
        int,
        str,
        tuple[str, int, int, int] | tuple[int, bytes],
    ]
)

_LOGGER = logging.getLogger(__name__)

if sys.platform != "win32":
    _SystemLoop = asyncio.SelectorEventLoop
elif sys.version_info >= (3, 15, 3) or (3, 14, 11) <= sys.version_info < (3, 15):
    _SystemLoop = asyncio.ProactorEventLoop
else:

    class _Proactor(asyncio.IocpProactor):
        """Goes on listening after a connection that ended before it was accepted.
        These Pythons stop. This can go once LedFx takes none of them any more:
        https://github.com/python/cpython/issues/93821"""

        def accept(self, listener):
            return self._loop.create_task(self._next_connection(listener))

        async def _next_connection(self, listener):
            while (connection := await super().accept(listener)) is None:
                _LOGGER.debug("A connection ended before LedFx accepted it")
                await asyncio.sleep(0)  # the rest of LedFx gets its turn
            return connection

        def _register(self, ov, obj, callback):
            def finish_accept(*args, finish=callback):
                try:
                    return finish(*args)
                except OSError as error:
                    if error.winerror != 64:  # ERROR_NETNAME_DELETED
                        raise

            if getattr(callback, "__name__", "") == "finish_accept":
                callback = finish_accept
            return super()._register(ov, obj, callback)

    class _SystemLoop(asyncio.ProactorEventLoop):
        def __init__(self) -> None:
            super().__init__(_Proactor())


class _Question(NamedTuple):
    """The arguments of socket.getaddrinfo, in its order."""

    host: str | bytes | None
    port: str | bytes | int | None
    family: int
    type: int
    proto: int
    flags: int


class LedFxLoop(_SystemLoop):
    """The system's event loop, except that it looks names up on daemon threads.
    asyncio's own way is the default executor. aiohttp and asyncio's connections
    ask the loop too, so this covers them.

    A name that is looked up already is not looked up a second time: both wait
    for the one answer. So a device that keeps trying to connect has one thread at
    a time, however long the DNS server is silent."""

    def __init__(self) -> None:
        super().__init__()
        self._lookups: dict[_Question, asyncio.Future[list[AddressInfo]]] = {}

    @override
    async def getaddrinfo(
        self,
        host: str | bytes | None,
        port: str | bytes | int | None,
        *,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[AddressInfo]:
        question = _Question(host, port, family, type, proto, flags)
        lookup = self._lookups.get(question)
        if lookup is None:
            lookup = start_on_a_daemon_thread(
                self,
                functools.partial(socket.getaddrinfo, *question),
                f"Name lookup: {host}",
            )
            self._lookups[question] = lookup
            lookup.add_done_callback(functools.partial(self._looked_up, question))
        # Not shield: it logs an error when the lookup fails after its caller left.
        await asyncio.wait({lookup})
        return lookup.result()

    def _looked_up(
        self, question: _Question, lookup: asyncio.Future[list[AddressInfo]]
    ) -> None:
        del self._lookups[question]
        # Retrieved here, as everyone who asked may have stopped waiting.
        lookup.exception()


_lock = threading.Lock()
# Guarded by _lock: the lookups that threads wait for, and how many cores stop.
_waited_for: set[Future[list[AddressInfo]]] = set()
_stopping = 0


def look_up_blocking(
    host: str, port: int, family: int = 0, type: int = 0
) -> list[AddressInfo]:
    """socket.getaddrinfo for a thread that LedFx's exit waits for: it raises
    OSError at once when LedFx stops. Not for the loop, which has getaddrinfo."""
    answer: Future[list[AddressInfo]] = Future()

    def ask() -> None:
        try:
            addresses = socket.getaddrinfo(host, port, family, type)
        except Exception as error:  # noqa: BLE001 - raised in the caller
            if answer.set_running_or_notify_cancel():
                answer.set_exception(error)
        else:
            if answer.set_running_or_notify_cancel():
                answer.set_result(addresses)

    with _lock:
        if _stopping:
            raise _not_looked_up(host)
        _waited_for.add(answer)
    try:
        threading.Thread(target=ask, name=f"Name lookup: {host}", daemon=True).start()
        return answer.result()
    except CancelledError:
        raise _not_looked_up(host) from None
    finally:
        with _lock:
            _waited_for.discard(answer)


def _not_looked_up(host: str) -> OSError:
    return OSError(f"LedFx is stopping: it did not look up {host}")


@contextmanager
def lookups_given_up() -> Generator[None, None, None]:
    """While LedFx stops, no look_up_blocking waits: those that do are let go,
    and later ones fail at once."""
    global _stopping
    with _lock:
        _stopping += 1
        for answer in _waited_for:
            answer.cancel()
    try:
        yield
    finally:
        with _lock:
            _stopping -= 1
