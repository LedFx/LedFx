"""LedFx's log, as it is written."""

import logging
from collections import deque
from datetime import UTC, datetime
from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.live import ClientMessage, Log, LogLevel, LogLine, Ok

live = LiveRouter(tag="log")

MAX_LINES = 200  # that wait for a slow client


class SubscribeLog(ClientMessage):
    """Hear what LedFx logs, from the level info up.

    The latest lines from before come first. Lines that wait for a slow client
    come together, and the oldest are left out when there are too many.
    """

    type: Literal["subscribe_log"]


@live.on(sends=[Log])
def subscribe_log(message: SubscribeLog, connection: Connection, ledfx: LedFxDep) -> Ok:
    waiting: deque[logging.LogRecord] = deque(maxlen=MAX_LINES)
    missed = 0

    def add(record: logging.LogRecord) -> None:
        nonlocal missed
        if len(waiting) == MAX_LINES:
            missed += 1
        waiting.append(record)
        connection.send_newest(message.id, take_lines)

    def take_lines() -> str:
        nonlocal missed
        lines = [_line(record) for record in waiting]
        log = Log(id=message.id, lines=lines, missed=missed)
        waiting.clear()
        missed = 0
        return log.as_json()

    connection.on_close(ledfx.log_queue.follow(add))
    return Ok(id=message.id)


def _line(record: logging.LogRecord) -> LogLine:
    return LogLine(
        time=datetime.fromtimestamp(record.created, UTC),
        level=_level(record.levelno),
        source=record.name,
        text=record.getMessage(),
    )


def _level(number: int) -> LogLevel:
    """A library can log at a level between these: that is the one below it."""
    if number >= logging.CRITICAL:
        return "critical"
    if number >= logging.ERROR:
        return "error"
    if number >= logging.WARNING:
        return "warning"
    return "info"
