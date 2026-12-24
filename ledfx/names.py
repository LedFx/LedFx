"""Names: the labels users give their devices, virtuals, scenes, presets,
playlists, integrations, sound servers, venues, colours, gradients and saved effects.

A name is unique within its kind, compared ignoring case and surrounding
spaces: "Kitchen" and " kitchen " are the same name. A device and a
virtual are different kinds, so a device and its own virtual share their
name. Only creating and renaming check it: a stored config that already
holds two such names loads as it is. For venues only v2 checks it: v1 may
use a name twice.

A name may not be blank either: nothing but spaces can't be read or chosen
in a list. That too is only checked when creating and renaming.
"""

import unicodedata
from collections.abc import Iterable, Mapping

from typing_extensions import override

from ledfx.errors import InUse, Invalid
from ledfx.messages import Sentence

# Where a clash is reported: the name inside a config object (virtuals,
# devices), or at the top of the request body (scenes, playlists).
NAME_IN_CONFIG: tuple[str, ...] = ("body", "config", "name")
NAME_IN_BODY: tuple[str, ...] = ("body", "name")


def comparable_name(name: str) -> str:
    """The form names are compared in: without surrounding spaces, and
    casefolded."""
    return name.strip().casefold()


def is_same_name(first: str, second: str) -> bool:
    """Whether two names are the same, ignoring case and surrounding
    spaces."""
    return comparable_name(first) == comparable_name(second)


# Letters and symbols of Unicode that show nothing. What else shows nothing is a
# control or a format character, a space, or a variation selector.
_SHOWS_NOTHING = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u2800\u3164\uffa0")


def _is_visible(char: str) -> bool:
    if char in _SHOWS_NOTHING or unicodedata.category(char) in ("Cc", "Cf"):
        return False
    is_variation = "\ufe00" <= char <= "\ufe0f" or "\U000e0100" <= char <= "\U000e01ef"
    return not char.isspace() and not is_variation


def shows_nothing(name: str) -> bool:
    """Whether nothing of a name can be seen: it is empty, or has only spaces and
    invisible characters."""
    return not any(map(_is_visible, name))


def is_control_character(char: str) -> bool:
    """Whether char is one that v2 takes in no name, such as a tab. Cc has the line
    break of a keyboard, Zl and Zp have Unicode's own two."""
    return unicodedata.category(char) in ("Cc", "Zl", "Zp")


# The most of a device's own name that is shown.
REPORTED_NAME_LENGTH = 64


def reported_name(name: object, otherwise: str) -> str:
    """The name a device on the network says it has, as a name that v2 takes: a space
    for a control character, no surrounding spaces, cut short, and "?" for what UTF-8
    can't hold. otherwise, if name is no text or shows nothing."""
    if not isinstance(name, str):
        return otherwise
    spaced = "".join(" " if is_control_character(char) else char for char in name)
    shown = spaced.strip()[:REPORTED_NAME_LENGTH].strip()
    if shows_nothing(shown):
        return otherwise
    return shown.encode("utf-8", "replace").decode("utf-8")


def is_blank(name: str) -> bool:
    """Whether a name holds nothing but spaces."""
    return name.strip() == ""


def keeps_its_name(stored_name: str, name: str) -> bool:
    """Whether name, given to something called stored_name, keeps its
    name: unchanged, or with only its case or surrounding spaces changed.
    A stored blank name is kept only as it is."""
    if name == stored_name:
        return True
    return not is_blank(name) and is_same_name(stored_name, name)


# By kind.
_NAME_MISSING = {
    "color": Sentence("color_name_missing", "A color needs a name"),
    "device": Sentence("device_name_missing", "A device needs a name"),
    "effect": Sentence("effect_name_missing", "An effect needs a name"),
    "gradient": Sentence("gradient_name_missing", "A gradient needs a name"),
    "hub": Sentence("hub_name_missing", "A bridge or server needs a name"),
    "integration": Sentence("integration_name_missing", "An integration needs a name"),
    "playlist": Sentence("playlist_name_missing", "A playlist needs a name"),
    "preset": Sentence("preset_name_missing", "A preset needs a name"),
    "scene": Sentence("scene_name_missing", "A scene needs a name"),
    "sendspin_server": Sentence(
        "sendspin_server_name_missing", "A Sendspin server needs a name"
    ),
    "snapcast_server": Sentence(
        "snapcast_server_name_missing", "A Snapcast server needs a name"
    ),
    "pad_set": Sentence("pad_set_name_missing", "A set of pads needs a name"),
    "virtual": Sentence("light_name_missing", "A light needs a name"),
}
_NAME_TAKEN = {
    "color": Sentence("color_name_taken", 'A color called "{name}" already exists'),
    "device": Sentence("device_name_taken", 'A device called "{name}" already exists'),
    "effect": Sentence("effect_name_taken", 'An effect called "{name}" already exists'),
    "gradient": Sentence(
        "gradient_name_taken", 'A gradient called "{name}" already exists'
    ),
    "hub": Sentence(
        "hub_name_taken", 'A bridge or server called "{name}" already exists'
    ),
    "integration": Sentence(
        "integration_name_taken", 'An integration called "{name}" already exists'
    ),
    "playlist": Sentence(
        "playlist_name_taken", 'A playlist called "{name}" already exists'
    ),
    "preset": Sentence("preset_name_taken", 'A preset called "{name}" already exists'),
    "scene": Sentence("scene_name_taken", 'A scene called "{name}" already exists'),
    "sendspin_server": Sentence(
        "sendspin_server_name_taken",
        'A Sendspin server called "{name}" already exists',
    ),
    "snapcast_server": Sentence(
        "snapcast_server_name_taken",
        'A Snapcast server called "{name}" already exists',
    ),
    "pad_set": Sentence(
        "pad_set_name_taken", 'A set of pads called "{name}" already exists'
    ),
    "virtual": Sentence("light_name_taken", 'A light called "{name}" already exists'),
}


def ensure_named(kind: str, name: str, *, loc: tuple[str | int, ...]) -> None:
    """Raise Invalid, at loc, when the name of a {kind} is blank."""
    if is_blank(name):
        raise Invalid(
            _NAME_MISSING[kind](),
            loc=loc,
            with_ids=f"{_with_article(kind)} needs a name",
        )


def ensure_unique_name(
    kind: str,
    name: str,
    existing: Mapping[str, str],
    exclude_id: str | None = None,
    *,
    loc: tuple[str | int, ...] = NAME_IN_CONFIG,
) -> None:
    """Raise Invalid when name is blank, and NameInUse when a {kind} other
    than exclude_id is already called name.

    existing maps the id of each {kind} to its name. exclude_id is the one
    being renamed, which may keep its name or change its case, even when it
    was stored before names were checked: blank, or with the name of
    another. A stored blank name may only be kept as it is."""
    if (
        exclude_id is not None
        and exclude_id in existing
        and keeps_its_name(existing[exclude_id], name)
    ):
        return
    ensure_named(kind, name, loc=loc)
    for other_id, other_name in existing.items():
        if other_id != exclude_id and is_same_name(other_name, name):
            raise NameInUse(kind, other_id, other_name, loc=loc)


def _with_article(kind: str) -> str:
    article = "An" if kind[0] in "aeiou" else "A"
    return f"{article} {kind}"


class NameInUse(InUse):
    """A name that the {kind} holder_id, called holder_name, already has.

    The detail, which v2 answers, is a sentence for people. str(), which v1
    answers and the log shows, has the kind as it is and the holder's id."""

    def __init__(
        self,
        kind: str,
        holder_id: str,
        holder_name: str,
        *,
        loc: tuple[str | int, ...] = NAME_IN_CONFIG,
    ) -> None:
        super().__init__(
            _NAME_TAKEN[kind](name=holder_name),
            kind,
            holder_id,
            loc=loc,
        )
        self.holder_name = holder_name

    @override
    def __str__(self) -> str:
        return (
            f'{_with_article(self.kind)} called "{self.holder_name}" already exists'
            f" ({self.holder_id})"
        )

    @override
    def __reduce__(self):
        return (
            type(self),
            (self.kind, self.holder_id, self.holder_name),
            self.__dict__,
        )


def name_and_id(name: str | None, item_id: str) -> str:
    """How the log shows a thing: "Kitchen (vrt_7k2m9x4qwe)". The name is for
    people, and the id finds the thing in config.json and the API. Only the
    id for a thing whose name is blank or not known, such as one that is
    gone."""
    if name is None or is_blank(name):
        return item_id
    return f"{name} ({item_id})"


def stored_name_and_id(config: Mapping[str, object], item_id: str) -> str:
    """name_and_id for a stored config that may not be valid."""
    name = config.get("name")
    return name_and_id(name if isinstance(name, str) else None, item_id)


def first_free_name(name: str, taken: Iterable[str]) -> str:
    """name, or the first of "name (2)", "name (3)", ... that is not the
    same as any name in taken. For names LedFx picks itself, such as a
    device's part or a discovered device, where refusing would lose it."""
    taken_names = {comparable_name(other) for other in taken}
    candidate = name
    number = 2
    while comparable_name(candidate) in taken_names:
        candidate = f"{name} ({number})"
        number += 1
    return candidate
