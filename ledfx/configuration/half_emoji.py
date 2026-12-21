"""Taking half an emoji through pydantic.

Text that was cut in the middle of an emoji holds half of it (a surrogate).
JSON allows that, and a stored name or key can hold one, but pydantic can't
read it from JSON, or write it as a key. Meanwhile each half has a stand-in: one
character for one, so that a length limit counts the same, from the last of the
characters that Unicode keeps for private use.
"""

from enum import Enum
from typing import TypeVar

from pydantic import BaseModel

M = TypeVar("M", bound=BaseModel)

_HALVES = range(0xD800, 0xE000)
_FIRST_STAND_IN = 0x10F000
# For translated(), and for str.translate.
TO_STAND_INS = {half: _FIRST_STAND_IN + n for n, half in enumerate(_HALVES)}
TO_HALVES = {stand_in: half for half, stand_in in TO_STAND_INS.items()}


def translated_model(model: M, table: dict[int, int]) -> M:
    """A copy of model with every text in it translated."""
    changed: dict[str, object] = {}
    for name, value in model:
        new_value = translated(value, table)
        if new_value != value:
            changed[name] = new_value
    return model.model_copy(update=changed)


def translated(value: object, table: dict[int, int]) -> object:
    """Leaves a tuple, a set, a SecretStr and the name of an extra field as they
    are: no stored model has text there that pydantic trips over. One that gets
    it needs a case here."""
    match value:
        case BaseModel():
            return translated_model(value, table)
        case dict():
            return {
                translated(key, table): translated(item, table)
                for key, item in value.items()
            }
        case list():
            return [translated(item, table) for item in value]
        case str() if not isinstance(value, Enum):
            return value.translate(table)
        case _:
            return value


def json_dump(model: BaseModel) -> dict[str, object]:
    """model.model_dump(mode="json"), also with half an emoji in a key."""
    try:
        return model.model_dump(mode="json")
    except UnicodeEncodeError:
        readable = translated_model(model, TO_STAND_INS)
        dumped = readable.model_dump(mode="json")
        return {name: translated(value, TO_HALVES) for name, value in dumped.items()}
