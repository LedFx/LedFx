"""What a setting takes, read from its field: options, or a number with limits."""

import math
from types import UnionType
from typing import Annotated, Literal, NamedTuple, Union, get_args, get_origin

import annotated_types
from pydantic.fields import FieldInfo

from ledfx.configuration.fields import OneOf


class Limits(NamedTuple):
    lower: float
    lower_open: bool  # lower itself is refused
    upper: float
    upper_open: bool


def metadata_of(info: FieldInfo) -> list[object]:
    """Constraints on the field plus those inside an ``Annotated[...] | None``."""
    found = list(info.metadata)
    for arg in get_args(info.annotation):
        found.extend(getattr(arg, "__metadata__", ()))
    return found


def base_type(info: FieldInfo) -> object:
    """The annotation without ``| None`` and ``Annotated[...]`` wrappers."""
    annotation = info.annotation
    args = [a for a in get_args(annotation) if a is not type(None)]
    if get_origin(annotation) in (Union, UnionType) and len(args) == 1:
        annotation = args[0]
    while get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    return annotation


def choices_of(info: FieldInfo) -> list[object]:
    for meta in metadata_of(info):
        if isinstance(meta, OneOf):
            return meta.values()
    base = base_type(info)
    if get_origin(base) is Literal:
        return list(get_args(base))
    return []


def limits_of(info: FieldInfo) -> Limits | None:
    """None if it isn't limited at both ends."""
    lower: float | None = None
    upper: float | None = None
    lower_open = upper_open = False
    for meta in metadata_of(info):
        if isinstance(meta, (annotated_types.Ge, annotated_types.Gt)):
            value = meta.ge if isinstance(meta, annotated_types.Ge) else meta.gt
            if isinstance(value, (int, float)):
                lower, lower_open = value, isinstance(meta, annotated_types.Gt)
        elif isinstance(meta, (annotated_types.Le, annotated_types.Lt)):
            value = meta.le if isinstance(meta, annotated_types.Le) else meta.lt
            if isinstance(value, (int, float)):
                upper, upper_open = value, isinstance(meta, annotated_types.Lt)
    if lower is None or upper is None or lower > upper:
        return None
    if lower == upper and (lower_open or upper_open):
        return None
    return Limits(lower, lower_open, upper, upper_open)


def value_at(info: FieldInfo, share: float) -> float | None:
    """The value at share (0 to 1) of the way along the slider of a setting. None if it
    has none: that needs a number, and a lowest and a highest that it takes."""
    base, limits = base_type(info), limits_of(info)
    if base not in (int, float) or limits is None:
        return None
    if limits.lower_open or limits.upper_open:
        return None
    value = limits.lower + (limits.upper - limits.lower) * share
    lowest, highest = limits.lower, limits.upper
    if base is int:
        value, lowest, highest = round(value), math.ceil(lowest), math.floor(highest)
    return min(highest, max(lowest, value))
