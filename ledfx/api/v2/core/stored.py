"""Validating what LedFx has stored, to show it or to apply a PATCH to it."""

import json
from collections.abc import Mapping
from typing import TypeVar

from pydantic import BaseModel, TypeAdapter

from ledfx.configuration.half_emoji import (
    TO_HALVES,
    TO_STAND_INS,
    translated,
    translated_model,
)

M = TypeVar("M", bound=BaseModel)


def validate_stored(
    model: type[M], data: Mapping[str, object], context: Mapping[str, object]
) -> M:
    """data validated as model, strictly and by the rules for JSON."""
    text = json.dumps(data, ensure_ascii=False)
    readable = text.translate(TO_STAND_INS)
    valid = model.model_validate_json(readable, strict=True, context=dict(context))
    return valid if readable == text else translated_model(valid, TO_HALVES)


def validate_stored_dict(
    adapter: TypeAdapter[dict[str, object]], data: Mapping[str, object]
) -> dict[str, object]:
    """validate_stored for a TypedDict."""
    text = json.dumps(data, ensure_ascii=False)
    readable = text.translate(TO_STAND_INS)
    valid = adapter.validate_json(readable, strict=True)
    if readable == text:
        return valid
    return {name: translated(value, TO_HALVES) for name, value in valid.items()}
