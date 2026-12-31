"""What LedFx told, by its key: its words change, and the key doesn't.

    with pytest.raises(Conflict, check=tells("name_in_use")):

And what it logged: how often, and by whom, whatever the words are."""

import logging
from collections.abc import Callable

import pytest
from pydantic import ValidationError

from ledfx.errors import field_error
from ledfx.messages import Message, MessageValue


def message_of(error: BaseException) -> Message:
    """The message that error has for people."""
    told = getattr(error, "told", None)
    assert isinstance(told, Message), f"{error!r} has no message with a key"
    return told


def tells(key: str, **values: MessageValue) -> Callable[[BaseException], bool]:
    """For check= of pytest.raises: the error's message has this key, and these values
    among its own."""

    def check(error: BaseException) -> bool:
        message = message_of(error)
        assert message.key == key
        assert values.items() <= message.values.items(), message.values
        return True

    return check


def refuses(*fields: tuple[str, str]) -> Callable[[ValidationError], bool]:
    """For check= of pytest.raises: pydantic refused these fields and no others, each
    as (field, type of the error). The type is the key, if LedFx says it."""

    def check(error: ValidationError) -> bool:
        refused = [
            (".".join(map(str, one["loc"])), field_error(one).type)
            for one in error.errors()
        ]
        assert refused == list(fields)
        return True

    return check


def logged(
    caplog: pytest.LogCaptureFixture, logger: str, level: int = logging.WARNING
) -> list[logging.LogRecord]:
    """What this logger logged at this level."""
    return [r for r in caplog.records if r.name == logger and r.levelno == level]
