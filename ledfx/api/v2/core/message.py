"""How v2 says which sentence it answers, beside the English."""

from collections.abc import Mapping
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.messages import Message, MessageValue, Told, message_in

# Describes a field message that stands beside the text in another field.
WHICH_SENTENCE = (
    "Which sentence {} is, for a client in another language. Null when there is "
    "none, or when it has no key yet: show the English"
)


class MessageKey(BaseModel):
    """Which sentence for people it is, and the values in it. A client that
    speaks another language than English looks the key up in its own texts. For a
    key that it doesn't know, it shows the English."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(
        description="Always the same for the same sentence, whatever its wording. A "
        "later LedFx can add keys"
    )
    params: dict[str, MessageValue] = Field(
        description="The values in the sentence by name, such as a light's name or a "
        "limit"
    )

    @classmethod
    def of(cls, message: Message) -> Self:
        return cls(key=message.key, params=as_params(message.values))


def as_params(values: Mapping[str, MessageValue]) -> dict[str, MessageValue]:
    """The values of a sentence, as an answer can hold them."""
    return {
        name: without_half_characters(value) if isinstance(value, str) else value
        for name, value in values.items()
    }


def without_half_characters(text: str) -> str:
    """text without half characters, which no JSON answer can hold: a name can
    be cut in the middle of an emoji."""
    return text.encode("utf-8", "replace").decode("utf-8")


def message_key(told: Told | None) -> MessageKey | None:
    """The key and values of what LedFx tells people, if it has a key."""
    message = message_in(told)
    return None if message is None else MessageKey.of(message)
