"""The one rule for the name that a request gives something."""

from typing import Annotated

from pydantic import AfterValidator, ValidationInfo
from pydantic_core import PydanticKnownError

from ledfx.configuration.fields import JsonExtra
from ledfx.messages import BadValue, Message
from ledfx.names import is_control_character, shows_nothing

MAX_NAME_LENGTH = 128


def _trimmed(name: str) -> str:
    """name without the spaces around it, or "" when nothing of it can be seen.
    Raises what pydantic does for one that is too long, and BadValue
    for one with a control character."""
    name = name.strip()
    if shows_nothing(name):
        return ""
    if any(map(is_control_character, name)):
        raise BadValue(
            Message(
                "name_has_control_character",
                "A name can't have a line break, a tab or another control character",
            )
        )
    if len(name) > MAX_NAME_LENGTH:
        raise PydanticKnownError("string_too_long", {"max_length": MAX_NAME_LENGTH})
    return name


def _is_changed(info: ValidationInfo) -> bool:
    """A PATCH also validates a stored name that it doesn't change, and that one
    stays as it is. The context says which fields it changes."""
    changed = (info.context or {}).get("fields", (info.field_name,))
    return info.field_name in changed


def _name(name: str, info: ValidationInfo) -> str:
    """A blank name goes on to the manager, which refuses it in its own words
    (ledfx.names). One of spaces goes as it is: the manager lets a stored one be
    sent back."""
    if not _is_changed(info) or not name.strip():
        return name
    return _trimmed(name)


def _label(name: str | None, info: ValidationInfo) -> str | None:
    if name is None or not _is_changed(info):
        return name
    return _trimmed(name) or None


# The validators check the length: it counts without the spaces around the name.
NAME_RULES = (
    JsonExtra({"minLength": 1, "maxLength": MAX_NAME_LENGTH}),
    AfterValidator(_name),
)
Name = Annotated[str, *NAME_RULES]
# The name of something that needs none. A blank one is none: null.
Label = Annotated[
    Annotated[str, JsonExtra({"maxLength": MAX_NAME_LENGTH})] | None,
    AfterValidator(_label),
]
