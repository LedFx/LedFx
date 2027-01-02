"""One client of the v2 websocket.

What waits to be sent is in three lanes, and one writer empties them in this
order: ordered messages (answers), changes (each thing once) and streams (only
the newest of each). So a slow client loses frames, never a change, and holds
up nobody else.
"""

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aiohttp import WSCloseCode, WSMsgType, web

from ledfx.api.v2.core.allowance import Allowance
from ledfx.api.v2.core.app import API_VERSION
from ledfx.api.v2.core.problem import ProblemError, logged_problem
from ledfx.api.v2.models.live import (
    MAX_ID,
    BinaryHeader,
    BinaryMessage,
    Changes,
    ClientMessage,
    Hello,
    Refused,
    ResourceNotice,
    ServerMessage,
)
from ledfx.api.websocket_stop import (
    StopLimit,
    call_on_stop,
    close_socket,
    flushed,
)
from ledfx.errors import Conflict
from ledfx.events import ResourceChange
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.api.v2.core.live import LiveMessages
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

MAX_MESSAGE_BYTES = 2**20  # a larger one ends the connection, with 1009
MAX_OPEN_IDS = 256
MAX_TAKING = 4  # streams that the client sends
MAX_WAITING = 256  # ordered messages
_READ_ON_BELOW = MAX_WAITING // 2
# A notice has the client read the resource again, and each step of a slider changes it.
SAME_CHANGE_AFTER_S = 0.25
# A timer of the loop ends up to this much early: 15.6 ms on Windows.
CLOCK_STEP_S = time.get_clock_info("monotonic").resolution
PING_SECONDS = 20.0
# How long a client has to take the rest and answer a close.
CLOSE_SECONDS = 10.0


# Takes a binary message whose length is as its header says.
TakesBinary = Callable[[BinaryHeader, bytes], None]


def _one_a_second() -> Allowance:
    return Allowance(per_second=1, at_once=1)


@dataclass(frozen=True)
class _Taker:
    """What takes the binary messages of an open id."""

    kind: BinaryMessage
    take: TakesBinary
    errors: Allowance = field(default_factory=_one_a_second)


class WaitingNotices:
    """What a subscription still has to hear of changes, each thing once. One that it
    heard of just now waits until SAME_CHANGE_AFTER_S later."""

    def __init__(self) -> None:
        self._waiting: dict[tuple[str, str | None], ResourceNotice] = {}
        # Until when each thing waits, and the change that it was sent with.
        self._held_back: dict[tuple[str, str | None], tuple[float, ResourceChange]] = {}

    def add(self, notices: Sequence[ResourceNotice]) -> None:
        for notice in notices:
            self._waiting[notice.resource, notice.id] = notice

    def take(self, now: float) -> list[ResourceNotice]:
        """Those that are sent now."""
        self._held_back = {
            thing: until
            for thing, until in self._held_back.items()
            if until[0] >= now + CLOCK_STEP_S
        }
        due = {
            thing: notice
            for thing, notice in self._waiting.items()
            # That it is gone, say, doesn't wait.
            if thing not in self._held_back
            or self._held_back[thing][1] != notice.change
        }
        for thing, notice in due.items():
            del self._waiting[thing]
            self._held_back[thing] = now + SAME_CHANGE_AFTER_S, notice.change
        return list(due.values())

    def next_at(self) -> float | None:
        """After take: when the next of those that still wait is due."""
        held_back = self._held_back
        return min((held_back[thing][0] for thing in self._waiting), default=None)


class Connection:
    """LedFx's end of one websocket. Loop only."""

    def __init__(
        self, ledfx: "LedFxCore", request: web.Request, messages: "LiveMessages"
    ) -> None:
        self.request = request
        self.client_id = uuid.uuid4().hex
        self.connected_at = time.time()
        self._ledfx = ledfx
        self._messages = messages
        self._socket = web.WebSocketResponse(
            heartbeat=PING_SECONDS,
            max_msg_size=MAX_MESSAGE_BYTES,
            compress=False,
            # Wait for room after every message, not after every 256 KB: a
            # frame that waits here can still give way to a newer one.
            writer_limit=0,
        )
        # What closes each open id, and what the message being handled opened.
        self._open: dict[int, list[Callable[[], None]]] = {}
        self._opened: list[Callable[[], None]] = []
        # The same for what takes the client's binary messages.
        self._takers: dict[int, _Taker] = {}
        self._new_taker: _Taker | None = None
        self._id_being_opened = 0
        self._errors_without_id = _one_a_second()
        # The three lanes; the last two by the id they belong to.
        self._ordered: deque[str] = deque()
        self._changes: dict[int, WaitingNotices] = {}
        self._newest: dict[int, bytes | str | Callable[[], str]] = {}
        self._work = asyncio.Event()
        # Clear while so many answers wait that LedFx reads no more messages.
        self._read_on = asyncio.Event()
        self._read_on.set()
        self._end: asyncio.Future[WSCloseCode] = (
            asyncio.get_running_loop().create_future()
        )

    # What a message handler uses

    @property
    def is_obs(self) -> bool:
        """Whether the client is a browser source of OBS, which says so."""
        return "OBS/" in self.request.headers.get("User-Agent", "")

    def on_close(self, callback: Callable[[], None]) -> None:
        """Call callback once what the message being handled opens has ended:
        closed, replaced, or with the connection."""
        self._opened.append(callback)

    def on_binary(self, kind: BinaryMessage, take: TakesBinary) -> None:
        """Give take the binary messages for the id of the message being handled,
        until that ends. It refuses one by raising. The client hears of that once a
        second at most. Call this before anything else is opened: a connection can
        have MAX_TAKING of these."""
        others = self._takers.keys() - {self._id_being_opened}
        if len(others) >= MAX_TAKING:
            raise Conflict(
                Message(
                    "too_many_streams_open",
                    "A connection can send {most} streams at a time",
                    most=MAX_TAKING,
                )
            )
        self._new_taker = _Taker(kind, take)

    def send(self, message: ServerMessage) -> None:
        """Send a message after those before it. A client that lets
        MAX_WAITING of them wait is told to connect again."""
        if self._end.done():
            return
        if len(self._ordered) >= MAX_WAITING:
            _LOGGER.info("A websocket client was too slow for its messages")
            self._end_with(WSCloseCode.TRY_AGAIN_LATER)
            return
        self._ordered.append(message.as_json())
        if len(self._ordered) >= _READ_ON_BELOW:
            self._read_on.clear()
        self._work.set()

    def send_changes(self, id: int, notices: Sequence[ResourceNotice]) -> None:
        """Send notices to the subscription id. One about the same thing as a
        notice that still waits takes its place."""
        if self._end.done() or not notices:
            return
        self._changes.setdefault(id, WaitingNotices()).add(notices)
        self._work.set()

    def send_newest(self, id: int, data: bytes | str | Callable[[], str]) -> None:
        """Send data to the stream id, instead of what still waits for it. A
        function is called for the text when its turn comes."""
        if self._end.done():
            return
        self._newest[id] = data
        self._work.set()

    # The connection itself

    async def run(self) -> web.WebSocketResponse:
        """Serve the client until it goes, falls too far behind or LedFx stops."""
        await self._socket.prepare(self.request)
        self.send(Hello(client_id=self.client_id, api_version=API_VERSION))
        cancel_stop = call_on_stop(
            self._ledfx, lambda: self._end_with(WSCloseCode.SERVICE_RESTART)
        )
        reader = asyncio.create_task(self._read())
        writer = asyncio.create_task(self._write())
        try:
            await asyncio.wait(
                {reader, writer, self._end}, return_when=asyncio.FIRST_COMPLETED
            )
            if _own_error(reader) or _own_error(writer):
                self._end_with(WSCloseCode.INTERNAL_ERROR)
        finally:
            self._end_with(WSCloseCode.OK)
            cancel_stop()
            self._takers.clear()
            for id in list(self._open):
                _call_each(self._open.pop(id))
            reader.cancel()
            writer.cancel()
            await asyncio.gather(reader, writer, return_exceptions=True)
            for error in (_own_error(reader), _own_error(writer)):
                if error is not None:
                    _LOGGER.error("A websocket connection failed", exc_info=error)
            await self._close_socket(self._end.result())
        return self._socket

    def _end_with(self, code: WSCloseCode) -> None:
        if not self._end.done():
            self._end.set_result(code)

    async def _close_socket(self, code: WSCloseCode) -> None:
        """Close the websocket. A client that takes nothing is dropped after
        CLOSE_SECONDS, or sooner when LedFx stops (close_socket)."""
        drop = asyncio.get_running_loop().call_later(CLOSE_SECONDS, self._drop)
        try:
            await close_socket(self._ledfx, self.request, self._socket, code)
        except asyncio.CancelledError:
            # aiohttp raises this too, at once, when the writer was cancelled
            # while it waited for room: the close frame is in the buffer.
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            stop_limit = StopLimit(self._ledfx, self.request)
            try:
                await flushed(self.request)
            finally:
                stop_limit.cancel()
        finally:
            drop.cancel()

    def _drop(self) -> None:
        if self.request.transport is not None:
            _LOGGER.info("Dropped a websocket client that did not take the close")
            self.request.transport.abort()

    async def _read(self) -> None:
        async for message in self._socket:
            if message.type is WSMsgType.TEXT:
                self._take(message.data)
            elif message.type is WSMsgType.BINARY:
                self._take_binary(message.data)
            # Messages can come without a pause: the rest of LedFx gets its turn.
            await asyncio.sleep(0)
            await self._read_on.wait()

    def _take(self, text: str) -> None:
        try:
            message = self._messages.parse(text)
        except ProblemError as err:
            self._refuse(_id_in(text), err)
            return
        try:
            answer = self._open_with(message.id, message)
        except Exception as err:  # noqa: BLE001 - told to the client as a Problem
            self._refuse(message.id, err)
            return
        if answer is not None:
            self.send(answer)

    def _take_binary(self, message: bytes) -> None:
        header = BinaryHeader.of(message)
        taker = None if header is None else self._takers.get(header.id)
        if header is None or taker is None:
            if self._errors_without_id.take():
                unexpected = Message(
                    "binary_message_not_expected",
                    "No open id accepts this binary message",
                )
                self._refuse(
                    None if header is None else header.id,
                    ProblemError(422, "validation", unexpected),
                )
            return
        try:
            _check_binary(taker.kind, header, message)
            taker.take(header, message)
        except Exception as err:  # noqa: BLE001 - told to the client as a Problem
            if taker.errors.take():
                self._refuse(header.id, err)

    def _refuse(self, id: int | None, err: Exception) -> None:
        self.send(Refused(id=id, problem=logged_problem(err, "websocket message")))

    def _open_with(self, id: int, message: ClientMessage) -> ServerMessage | None:
        """Let the message's handler open what it asks for under id, in the
        place of what id named. When it is refused, that stays as it was."""
        opened: list[Callable[[], None]] = []
        self._opened = opened
        self._new_taker, self._id_being_opened = None, id
        # Set aside: what waits for id from now on is the new message's.
        changes, newest = self._changes.pop(id, None), self._newest.pop(id, None)
        try:
            answer = self._messages.handle(message, self)
            if opened and id not in self._open and len(self._open) >= MAX_OPEN_IDS:
                raise Conflict(
                    Message(
                        "too_many_ids_open",
                        "A connection can have {most} ids open",
                        most=MAX_OPEN_IDS,
                    )
                )
        except Exception:
            _call_each(opened)
            self._changes.pop(id, None)
            self._newest.pop(id, None)
            if changes is not None:
                self._changes[id] = changes
            if newest is not None:
                self._newest[id] = newest
            raise
        _call_each(self._open.pop(id, []))
        self._takers.pop(id, None)
        if opened:
            self._open[id] = opened
        if self._new_taker is not None:
            self._takers[id] = self._new_taker
        return answer

    async def _write(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            nexts = [waiting.next_at() for waiting in self._changes.values()]
            next_at = min((at for at in nexts if at is not None), default=None)
            timer = None if next_at is None else loop.call_at(next_at, self._work.set)
            await self._work.wait()
            if timer is not None:
                timer.cancel()
            self._work.clear()
            while (data := self._next()) is not None:
                if isinstance(data, str):
                    await self._socket.send_str(data)
                else:
                    await self._socket.send_bytes(data)

    def _next(self) -> str | bytes | None:
        """Take what is sent next, from the first lane that has something."""
        if self._ordered:
            message = self._ordered.popleft()
            if len(self._ordered) < _READ_ON_BELOW:
                self._read_on.set()
            return message
        now = asyncio.get_running_loop().time()
        for id, waiting in self._changes.items():
            if notices := waiting.take(now):
                # As below: the others go first the next time.
                self._changes[id] = self._changes.pop(id)
                return Changes(id=id, changes=notices).as_json()
        if self._newest:
            # The stream that waits longest: one sent goes to the back.
            data = self._newest.pop(next(iter(self._newest)))
            return data() if callable(data) else data
        return None


def _check_binary(kind: BinaryMessage, header: BinaryHeader, message: bytes) -> None:
    """Raises ProblemError when message isn't one of kind, as long as it says."""
    if header.kind != kind.kind:
        told = Message(
            "binary_message_of_another_kind",
            "This id accepts binary messages of the kind {kind}, not {sent}",
            kind=kind.kind,
            sent=header.kind,
        )
        raise ProblemError(422, "validation", told)
    if len(message) != kind.length(header):
        told = Message(
            "binary_message_length_wrong",
            "The message's header says it has {expected} bytes, but it has {bytes}",
            expected=kind.length(header),
            bytes=len(message),
        )
        raise ProblemError(422, "validation", told)


def _call_each(callbacks: Sequence[Callable[[], None]]) -> None:
    for callback in callbacks:
        try:
            callback()
        except Exception:  # the others must still run
            _LOGGER.exception("Could not close what a websocket message opened")


def _own_error(task: asyncio.Task[None]) -> BaseException | None:
    """What ended task, if that is an error of LedFx's own: not its cancel, nor
    a client that went."""
    if not task.done() or task.cancelled():
        return None
    error = task.exception()
    return None if isinstance(error, ConnectionError) else error


def _id_in(text: str) -> int | None:
    """The id of a message that is not valid otherwise, for its answer."""
    try:
        message = json.loads(text)
    except (ValueError, RecursionError):  # not JSON, or nested too deep
        return None
    id = message.get("id") if isinstance(message, dict) else None
    # Not a bool, which is an int too.
    return id if type(id) is int and 0 <= id <= MAX_ID else None
