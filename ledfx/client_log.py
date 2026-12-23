"""Lines that clients write to LedFx's log."""

import logging
import time
from typing import ClassVar

from ledfx.errors import Invalid, LedFxError
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

MAX_LINE_LENGTH = 200
SECONDS_BETWEEN_LINES = 1
# How long a client that stopped writing is remembered.
_FORGET_AFTER_S = 1800


class RateLimited(LedFxError):
    """The client sent too much in a short time."""

    status: ClassVar[int] = 429
    problem: ClassVar[str] = "rate-limited"
    title: ClassVar[str] = "Rate limited"


class ClientLog:
    """Writes lines from clients to the log: one a second for each address,
    printable ASCII only, as nobody vouches for them. Loop only."""

    def __init__(self) -> None:
        self._last_line_at: dict[str, float] = {}

    def write(self, text: str, address: str) -> None:
        """Log text, cut to MAX_LINE_LENGTH and without what isn't printable
        ASCII. Raises Invalid when that leaves nothing, and RateLimited."""
        line = "".join(char for char in text.strip() if 32 <= ord(char) < 127)
        line = line[:MAX_LINE_LENGTH]
        if not line:
            raise Invalid(
                Message("log_text_not_printable", "Text must contain ASCII characters.")
            )
        now = time.monotonic()
        self._last_line_at = {
            other: at
            for other, at in self._last_line_at.items()
            if now - at <= _FORGET_AFTER_S
        }
        last_line_at = self._last_line_at.get(address, float("-inf"))
        if now - last_line_at < SECONDS_BETWEEN_LINES:
            raise RateLimited(
                Message("log_lines_too_many", "Rate limit exceeded. Try again later.")
            )
        self._last_line_at[address] = now
        _LOGGER.info("Frontend log: %s", line)
