"""Saved colours and gradients for tests, by name."""

from collections.abc import Mapping

from ledfx.configuration.models import SavedColor, SavedGradient
from ledfx.ids import IdKind, id_from_number

# Far from the first ids, which are the built-in ones.
_FIRST = 1000


def color_id(number: int) -> str:
    """The id of the colour that saved_colors gives this place, from 0."""
    return id_from_number(IdKind.COLOR, _FIRST + number)


def gradient_id(number: int) -> str:
    return id_from_number(IdKind.GRADIENT, _FIRST + number)


def saved_colors(values: Mapping[str, str]) -> dict[str, SavedColor]:
    """config.user_colors with these colours, by name."""
    return {
        color_id(number): SavedColor(name=name, value=value)
        for number, (name, value) in enumerate(values.items())
    }


def saved_gradients(values: Mapping[str, str]) -> dict[str, SavedGradient]:
    return {
        gradient_id(number): SavedGradient(name=name, value=value)
        for number, (name, value) in enumerate(values.items())
    }


def values_by_name(
    stored: Mapping[str, SavedColor] | Mapping[str, SavedGradient],
) -> dict[str, str]:
    """What is stored, as name to value."""
    return {entry.name: entry.value for entry in stored.values()}
