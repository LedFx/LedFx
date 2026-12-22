"""What a migration changed that the user, or a program that uses LedFx, may
have to know.

It holds ids, names and reasons. It never holds an entry or a config, which
can have passwords in them.
"""

from dataclasses import dataclass, field
from typing import Literal, NotRequired, TypedDict

_LONGEST_ID = 100

ReportedKind = Literal[
    "device", "virtual", "scene", "user_preset", "playlist", "integration"
]


class ChangedIds(TypedDict):
    """The new id of each thing by its old one. One that isn't here kept its
    id."""

    devices: dict[str, str]
    virtuals: dict[str, str]
    scenes: dict[str, str]
    playlists: dict[str, str]
    integrations: dict[str, str]
    venues: dict[str, str]
    user_presets: dict[str, dict[str, str]]
    """By effect type."""


def no_changed_ids() -> ChangedIds:
    return {
        "devices": {},
        "virtuals": {},
        "scenes": {},
        "playlists": {},
        "integrations": {},
        "venues": {},
        "user_presets": {},
    }


# "from" is a keyword, so this one can't be a class.
Renamed = TypedDict(
    "Renamed", {"kind": ReportedKind, "id": str, "from": str, "to": str}
)
"""A thing that got another name. The id is its new one."""


class Removed(TypedDict):
    """An entry, a reference or a value that is gone."""

    path: str
    reason: str


class Kept(TypedDict):
    """A reference that names nothing, and stays."""

    path: str
    reason: str
    value: NotRequired[str]
    """Left out when it is too long for an id, so may be anything."""


@dataclass
class MigrationReport:
    """Filled in by the steps. Paths are those of the old file."""

    ids: ChangedIds = field(default_factory=no_changed_ids)
    renamed: list[Renamed] = field(default_factory=list[Renamed])
    removed: list[Removed] = field(default_factory=list[Removed])
    kept: list[Kept] = field(default_factory=list[Kept])

    @property
    def is_empty(self) -> bool:
        return (
            self.ids == no_changed_ids()
            and self.renamed == []
            and self.removed == []
            and self.kept == []
        )

    def add_renamed(
        self, kind: ReportedKind, new_id: str, old_name: str, new_name: str
    ) -> None:
        self.renamed.append(
            {"kind": kind, "id": new_id, "from": old_name, "to": new_name}
        )

    def add_removed(self, path: str, reason: str) -> None:
        self.removed.append({"path": path, "reason": reason})

    def add_kept(self, path: str, reason: str, value: str | None = None) -> None:
        kept: Kept = {"path": path, "reason": reason}
        if value is not None and len(value) <= _LONGEST_ID:
            kept["value"] = value
        self.kept.append(kept)


def id_in_path(old_id: str) -> str:
    """old_id as part of a path. One too long for an id may be anything, so
    it isn't shown."""
    return old_id if len(old_id) <= _LONGEST_ID else "..."
