"""Names: the labels users give their devices, virtuals, scenes, presets,
playlists and integrations.

A name is unique within its kind, compared ignoring case and surrounding
spaces: "Kitchen" and " kitchen " are the same name. A device and a
virtual are different kinds, so a device and its own virtual share their
name. Only creating and renaming check it: a stored config that already
holds two such names loads as it is.
"""

from collections.abc import Iterable, Mapping

from ledfx.errors import Conflict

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


def is_blank(name: str) -> bool:
    """Whether a name holds nothing but spaces."""
    return name.strip() == ""


def ensure_unique_name(
    kind: str,
    name: str,
    existing: Mapping[str, str],
    exclude_id: str | None = None,
    *,
    loc: tuple[str | int, ...] = NAME_IN_CONFIG,
) -> None:
    """Raise Conflict when a {kind} other than exclude_id is already called
    name.

    existing maps the id of each {kind} to its name. exclude_id is the one
    being renamed, which may keep its name or change its case, even when a
    config stored before names were unique gives another the same name."""
    if (
        exclude_id is not None
        and exclude_id in existing
        and is_same_name(existing[exclude_id], name)
    ):
        return
    for other_id, other_name in existing.items():
        if other_id != exclude_id and is_same_name(other_name, name):
            raise name_in_use(kind, other_id, other_name, loc=loc)


def name_in_use(
    kind: str,
    holder_id: str,
    holder_name: str,
    *,
    loc: tuple[str | int, ...] = NAME_IN_CONFIG,
) -> Conflict:
    """The Conflict for a name the {kind} holder_id, called holder_name,
    already has."""
    article = "An" if kind[0] in "aeiou" else "A"
    return Conflict(
        f'{article} {kind} called "{holder_name}" already exists ({holder_id})',
        loc=loc,
    )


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
