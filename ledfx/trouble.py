"""Why something LedFx connects to does not work, and since when: a device
that is offline, or an integration that cannot connect.

Kept in memory only: after a restart of LedFx it starts again."""

from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Trouble:
    """What is wrong now. Never changed, only replaced whole, so any
    thread can read it."""

    # One sentence for people, written by LedFx. Never an exception's own
    # text: a library's can hold a URL with a token.
    reason: str
    # When it stopped working, in UTC.
    since: datetime


def trouble_after_failure(previous: Trouble | None, reason: str) -> Trouble:
    """The trouble after one more failure. previous is the trouble until
    now, or None if all was well: a failure in a row keeps its start, and
    gives the latest reason."""
    since = datetime.now(UTC) if previous is None else previous.since
    return Trouble(reason, since)
