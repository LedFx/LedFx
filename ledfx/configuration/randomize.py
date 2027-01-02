"""Random settings for an effect: the v1 and v2 "randomize" actions."""

import math
import random
from collections.abc import Collection

from pydantic import BaseModel, BeforeValidator, ValidationError

from ledfx.configuration.field_kinds import (
    base_type,
    choices_of,
    limits_of,
    metadata_of,
)


def randomize_effect_config(
    model: type[BaseModel], ignored: Collection[str]
) -> dict[str, object]:
    """Randomize supported settings without guessing values for unknown fields.

    Booleans and choices always; numbers only for coerced fields with both
    bounds (CoercedInt/CoercedFloat with ge/le or gt/lt).
    Every value is checked against the field, so exclusive bounds and extra
    validators are respected.
    """
    result: dict[str, object] = {}
    for name, info in model.model_fields.items():
        if name in ignored:
            continue
        base = base_type(info)
        choices = choices_of(info)
        value: object
        if base is bool:
            value = random.choice([True, False])
        elif choices:
            value = random.choice(choices)
        elif base in (int, float) and any(
            isinstance(m, BeforeValidator) for m in metadata_of(info)
        ):
            limits = limits_of(info)
            if limits is None:
                continue
            lower, lower_open, upper, upper_open = limits
            if base is int:
                low = math.floor(lower) + 1 if lower_open else math.ceil(lower)
                high = math.ceil(upper) - 1 if upper_open else math.floor(upper)
                if low > high:
                    continue
                value = random.randint(low, high)
            else:
                value = random.uniform(lower, upper)
                # uniform() can return an endpoint; step inside an exclusive one.
                if lower_open and value <= lower:
                    value = math.nextafter(lower, upper)
                if upper_open and value >= upper:
                    value = math.nextafter(upper, lower)
        else:
            continue
        try:
            model.model_validate({name: value})
        except ValidationError as err:
            if any(e["loc"][:1] == (name,) for e in err.errors()):
                continue
        result[name] = value
    return result
