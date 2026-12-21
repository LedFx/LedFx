"""Validating what LedFx has stored, to show it or to apply a PATCH to it."""

import json
from collections.abc import Mapping
from enum import Enum
from typing import TypeVar

from pydantic import BaseModel, TypeAdapter

M = TypeVar("M", bound=BaseModel)

# Pydantic's JSON parser refuses half an emoji, which JSON allows and a stored
# name can hold. While it reads, each half (a surrogate) has a stand-in: one
# character for one, so that a length limit counts the same, from the last of
# the characters that Unicode keeps for private use.
_HALVES = range(0xD800, 0xE000)
_FIRST_STAND_IN = 0x10F000
_STAND_IN = {half: _FIRST_STAND_IN + n for n, half in enumerate(_HALVES)}
_HALF = {stand_in: half for half, stand_in in _STAND_IN.items()}


def validate_stored(
    model: type[M], data: Mapping[str, object], context: Mapping[str, object]
) -> M:
    """data validated as model, strictly and by the rules for JSON."""
    text = json.dumps(data, ensure_ascii=False)
    readable = text.translate(_STAND_IN)
    valid = model.model_validate_json(readable, strict=True, context=dict(context))
    return valid if readable == text else _with_halves(valid)


def validate_stored_dict(
    adapter: TypeAdapter[dict[str, object]], data: Mapping[str, object]
) -> dict[str, object]:
    """validate_stored for a TypedDict."""
    text = json.dumps(data, ensure_ascii=False)
    readable = text.translate(_STAND_IN)
    valid = adapter.validate_json(readable, strict=True)
    if readable == text:
        return valid
    return {name: _value_with_halves(value) for name, value in valid.items()}


def _with_halves(model: M) -> M:
    """A copy of model with its half emojis back."""
    values = {name: getattr(model, name) for name in model.model_fields_set}
    return model.model_copy(
        update={name: _value_with_halves(value) for name, value in values.items()}
    )


def _value_with_halves(value: object) -> object:
    """Leaves a tuple, a set, a SecretStr and the name of an extra field as they
    are, stand-ins and all: no stored model that v2 shows or changes has text
    there. One that gets it needs a case here."""
    match value:
        case BaseModel():
            return _with_halves(value)
        case dict():
            return {
                _value_with_halves(key): _value_with_halves(item)
                for key, item in value.items()
            }
        case list():
            return [_value_with_halves(item) for item in value]
        case str() if not isinstance(value, Enum):
            return value.translate(_HALF)
        case _:
            return value
