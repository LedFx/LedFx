"""Why something LedFx connects to does not work, and since when: a device
that is offline, or an integration that cannot connect.

Kept in memory only: after a restart of LedFx it starts again."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from ledfx.messages import Message, Sentence, Told, message_in

# What devices, integrations and hubs have in common.
NO_ANSWER = Sentence("address_not_answering", "No answer from {address}.")
CONNECTION_LOST = Sentence("connection_lost", "The connection to {address} was lost.")
NOT_CONNECTED = Sentence("connection_not_made", "LedFx could not connect to {address}.")

# Of a Sendspin or Snapcast server.
SOUND_SERVER_NOT_REACHED = Sentence(
    "sound_server_not_reached",
    "The sound server at {address} can't be reached. Check that it's switched on and "
    "that its address is correct.",
)
# One that restarts can miss an attempt to connect, but hardly two in a row.
ATTEMPTS_BEFORE_NOT_REACHED = 2


# What came of the last question that LedFx asked a device: unknown if it asked
# none, as a device is only asked when it is set up and when it connects, and
# most that take UDP never answer.
Contact = Literal["answered", "no_answer", "unknown"]


class TroubleCode(StrEnum):
    """What kind of trouble it is, for programs. A later LedFx can add a code:
    treat one you don't know as other.

    - no_answer: nothing answers at the address
    - unknown_host: the name of the host leads to no address
    - wrong_login: the login is missing, or was not accepted
    - refused: it answered, and turned LedFx away for another reason
    - lost: it was connected, and the connection ended
    - not_this_service: something answers, but not what LedFx looks for
    - too_old: it answers, and needs a newer version
    - unsupported: it answers, but can't do what LedFx needs
    - in_use: something else is using it
    - settings: its settings in LedFx can't work, or name what isn't there
    - local: the fault is on the computer that LedFx runs on
    - hub: the bridge or server that a device is behind can't be used, and says why
    - other: anything else
    """

    NO_ANSWER = "no_answer"
    UNKNOWN_HOST = "unknown_host"
    WRONG_LOGIN = "wrong_login"
    REFUSED = "refused"
    LOST = "lost"
    NOT_THIS_SERVICE = "not_this_service"
    TOO_OLD = "too_old"
    UNSUPPORTED = "unsupported"
    IN_USE = "in_use"
    SETTINGS = "settings"
    LOCAL = "local"
    HUB = "hub"
    OTHER = "other"


@dataclass(frozen=True)
class Trouble:
    """What is wrong now. Never changed, only replaced whole, so any
    thread can read it."""

    # One sentence for people, written by LedFx. Never an exception's own
    # text, nor as a value in it: a library's can hold a URL with a token.
    told: Told
    # When it stopped working, in UTC.
    since: datetime
    # None for a device's own trouble, until devices say it.
    code: TroubleCode | None = None

    @property
    def reason(self) -> str:
        """The sentence, in English."""
        return str(self.told)

    @property
    def message(self) -> Message | None:
        """The sentence with its key and values; None if it has no key yet."""
        return message_in(self.told)


def trouble_after_failure(
    previous: Trouble | None, told: Told, code: TroubleCode | None = None
) -> Trouble:
    """The trouble after one more failure. previous is the trouble until
    now, or None if all was well: a failure in a row keeps its start, and
    gives the latest sentence and code."""
    since = datetime.now(UTC) if previous is None else previous.since
    return Trouble(told, since, code)
