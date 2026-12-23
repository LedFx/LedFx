"""Sentences for people that a client can show in its own language.

LedFx says them in English. Beside the English a client gets the key, which
says which sentence it is, and the values in it. It looks the key up in its own
language, and shows the English when it has none.

    raise Conflict(Message("light_not_active", '"{name}" is not active', name=name))

The key and the English stand in the code as they are, never as an f-string or
a variable: tests/test_messages.py reads them there. How to choose a key, and
what may be a value, is in docs/developer/messages.md.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

MessageValue = str | int | float | bool


@dataclass(frozen=True, init=False)
class Message:
    """One sentence, with the values in it. str() is the English."""

    key: str
    english: str
    values: Mapping[str, MessageValue] = field(hash=False)

    def __init__(self, key: str, english: str, /, **values: MessageValue) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "english", english)
        object.__setattr__(self, "values", values)

    def __str__(self) -> str:
        return self.english.format_map(self.values)

    def __reduce__(self) -> tuple[object, ...]:
        return _message_again, (self.key, self.english, dict(self.values))


def _message_again(
    key: str, english: str, values: Mapping[str, MessageValue]
) -> Message:
    return Message(key, english, **values)


@dataclass(frozen=True)
class Sentence:
    """A sentence that is said in several places: written once, and called with
    its values."""

    key: str
    english: str

    def __call__(self, **values: MessageValue) -> Message:
        return Message(self.key, self.english, **values)


# What LedFx tells people. A plain str is a sentence that has no key yet, so
# clients can only show it in English.
Told = str | Message


class BadValue(ValueError):
    """What a validator says of a value that it refuses. API v2 answers told, with
    its key. str() is what v1 answers: the same text, or v1_text where v1 has
    said it in another way."""

    def __init__(self, told: Told, *, v1_text: str | None = None) -> None:
        super().__init__(str(told) if v1_text is None else v1_text)
        self.told = told


def message_in(told: Told | None) -> Message | None:
    """The message, if it has a key."""
    return told if isinstance(told, Message) else None
