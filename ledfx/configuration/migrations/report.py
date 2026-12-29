"""What a migration changed that the user, or a program that uses LedFx, may
have to know.

It holds ids, names and reasons. It never holds an entry or a config, which
can have passwords in them.
"""

import traceback
from dataclasses import dataclass, field
from typing import Literal, NamedTuple, NotRequired, TypedDict

_LONGEST_ID = 100

ReportedKind = Literal[
    "device", "virtual", "scene", "user_preset", "playlist", "integration", "venue"
]

ThingKind = Literal[ReportedKind, "gradient"]

ReportCode = Literal[
    "missing_reference",
    "became_gap",
    "became_device",
    "gap_device",
    "second_own_virtual",
    "too_many_segments",
    "equal_gradient",
    "unreadable_hub",
    "unreadable_song_moment",
    "song_moments_start_again",
    "too_many_leds_for_hyperhdr",
    "dark_when_a_light_stops",
    "blender_took_in_its_lights",
    "blender_can_light_up_again",
    "unused_light_of_a_blender",
    "light_of_a_blender_stays",
    "too_many_channels_in_a_universe",
]
"""Why an entry is in the report, for a program: the reason is for people."""


@dataclass(frozen=True)
class Cause:
    code: ReportCode
    reason: str
    missing: ReportedKind | None = None
    """What kind of thing a reference names that isn't there."""


def no_such(kind: ReportedKind) -> Cause:
    """A reference names a thing of this kind that isn't there."""
    word = {"user_preset": "preset", "venue": "set of pads"}.get(kind, kind)
    return Cause("missing_reference", f"no such {word}", kind)


class Thing(TypedDict):
    """What an entry of the report is about, such as the scene that had the
    reference."""

    kind: ThingKind
    id: str
    """Its id when the step ran. A later step may have changed it: then
    ChangedIds has the new one."""
    effect_type: NotRequired[str]
    """A user preset's: two effect types can have a preset with one id."""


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
    code: ReportCode
    missing: ReportedKind | None
    thing: Thing | None
    """None for a setting of LedFx itself, and when the id may be anything."""


class Kept(Removed):
    """A reference that names nothing, and stays."""

    value: NotRequired[str]
    """Left out when it is too long for an id, so may be anything."""


class GoneLight(NamedTuple):
    """A light that went into a Blender."""

    turn: int  # its "rotate"
    effect: dict[str, object] | None  # the last that it showed
    brightness: float  # its own
    # Whether the Blender shows its last effect now, also if the light was off.
    shows_when_off: bool = False


@dataclass
class MigrationReport:
    """Filled in by the steps. Paths are those of the old file."""

    ids: ChangedIds = field(default_factory=no_changed_ids)
    renamed: list[Renamed] = field(default_factory=list[Renamed])
    removed: list[Removed] = field(default_factory=list[Removed])
    kept: list[Kept] = field(default_factory=list[Kept])
    # Those that went into a Blender, by id. Not in the report's file: they are for the
    # silence scene's, which has to change too.
    gone_lights: dict[str, GoneLight] = field(default_factory=dict[str, GoneLight])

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

    def add_removed(self, path: str, cause: Cause, thing: Thing | None) -> None:
        self.removed.append(
            {
                "path": path,
                "reason": cause.reason,
                "code": cause.code,
                "missing": cause.missing,
                "thing": thing,
            }
        )

    def add_kept(
        self, path: str, cause: Cause, thing: Thing | None, value: str | None = None
    ) -> None:
        kept: Kept = {
            "path": path,
            "reason": cause.reason,
            "code": cause.code,
            "missing": cause.missing,
            "thing": thing,
        }
        if value is not None and len(value) <= _LONGEST_ID:
            kept["value"] = value
        self.kept.append(kept)


def thing_with_old_id(kind: ThingKind, old_id: str) -> Thing | None:
    """The thing that has old_id. None for one too long for an id, which may
    be anything, so isn't stored."""
    if len(old_id) > _LONGEST_ID:
        return None
    return {"kind": kind, "id": old_id}


def id_in_path(old_id: str) -> str:
    """old_id as part of a path. One too long for an id may be anything, so
    it isn't shown."""
    return old_id if len(old_id) <= _LONGEST_ID else "..."


def where_it_failed(error: Exception) -> str:
    """The type and place of an error of run_migrations. Not its text, which can
    quote a value of the config: a password, say."""
    place = traceback.extract_tb(error.__traceback__)[-1]
    return f"{type(error).__name__} in {place.filename}, line {place.lineno}"
