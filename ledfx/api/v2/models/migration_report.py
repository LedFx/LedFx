"""The report of what the last update of LedFx changed in the config."""

from typing import Annotated, Literal, Self

from pydantic import (
    AliasChoices,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from ledfx.configuration.migration_report import MigrationReports, StoredReport
from ledfx.configuration.migrations.report import ReportCode


def _as_v2_names_it(stored_kind: object) -> object:
    """The report on the disk has the word of config.json for a set of pads."""
    return "pad_set" if stored_kind == "venue" else stored_kind


ReportedKind = Annotated[
    Literal[
        "device",
        "virtual",
        "scene",
        "user_preset",
        "playlist",
        "integration",
        "pad_set",
    ],
    BeforeValidator(_as_v2_names_it),
]
ThingKind = Annotated[
    Literal[
        "device",
        "virtual",
        "scene",
        "user_preset",
        "playlist",
        "integration",
        "pad_set",
        "gradient",
    ],
    BeforeValidator(_as_v2_names_it),
]


class ChangedIds(BaseModel):
    """The new id of each thing by its old one. One that isn't here kept its id."""

    devices: dict[str, str]
    virtuals: dict[str, str]
    scenes: dict[str, str]
    playlists: dict[str, str]
    integrations: dict[str, str]
    pad_sets: dict[str, str] = Field(
        validation_alias=AliasChoices("pad_sets", "venues")
    )
    user_presets: dict[str, dict[str, str]] = Field(description="By effect type.")


class RenamedThing(BaseModel):
    """A thing that got another name."""

    kind: ReportedKind
    id: str = Field(description="Its new id.")
    from_name: str = Field(alias="from")
    to_name: str = Field(alias="to")


class ReportedThing(BaseModel):
    """What an entry of the report is about, as it is now."""

    kind: ThingKind
    id: str | None = Field(description="Null when it is gone.")
    name: str | None = Field(
        default=None, description="Null when it is gone, or has no name."
    )
    effect_id: str | None = Field(
        default=None,
        # The report on the disk has the word of config.json.
        validation_alias=AliasChoices("effect_id", "effect_type"),
        description="A user preset's: its id is unique among those of this effect.",
    )


class RemovedReference(BaseModel):
    """An entry, a reference or a value that is gone."""

    path: str = Field(description="Where it was in the old config.json.")
    code: ReportCode | None = Field(
        description=(
            "Why. Null in a report that a development build wrote before there "
            "were codes: show the reason. missing_reference: it names a thing that isn't there. "
            "became_gap: pixels of a virtual are a gap now, not on a device. "
            "became_device: pixels of a virtual that may have been a gap are on "
            "a device now. "
            "gap_device: a device or virtual that only stood for a gap. "
            "second_own_virtual: another virtual is the device's own already. "
            "too_many_segments: a Govee light can't have as many. "
            "equal_gradient: another saved gradient has the same value, and "
            "lights refer to that one. "
            "unreadable_hub: LedFx can't read where a device's bridge or server is. "
            "unreadable_song_moment: LedFx can't read at which moment of a song the "
            "scene starts. "
            "song_moments_start_again: scenes that were chosen for moments of songs "
            "did nothing, as the Spotify integration is switched off or gone. They can "
            "start now, whatever plays the song. "
            "too_many_leds_for_hyperhdr: HyperHDR can't take as many. The light has the "
            "format DNRGB now. "
            "dark_when_a_light_stops: the setting flush_on_deactivate was off, and is on "
            "now. "
            "blender_took_in_its_lights: a Blender took in effects of virtuals without "
            "LEDs, which are gone. It can look a little different. "
            "blender_can_light_up_again: the same, and one of those virtuals was "
            "switched off, so the Blender could stay dark. "
            "unused_light_of_a_blender: LedFx 2 made this virtual without LEDs for a "
            "Blender, and none used it any more. "
            "light_of_a_blender_stays: LedFx 2 made this virtual for a Blender. The "
            "reason says why it is still there. "
            "too_many_channels_in_a_universe: an E1.31 device had more than a universe "
            "has. It has 512 now. "
            "A later version can have more codes: "
            "show the reason for one you don't know."
        )
    )
    reason: str = Field(description="The same in words, for people.")
    missing: ReportedKind | None = Field(
        description="For missing_reference: the kind of the thing that isn't there."
    )
    thing: ReportedThing | None = Field(
        description=(
            "What the path is in, such as the scene that had the reference. "
            "Null for a setting of LedFx itself, and when it can't be told."
        )
    )

    @model_validator(mode="before")
    @classmethod
    def _without_a_code(cls, stored: object) -> object:
        """An entry that a build from before the codes wrote has only its path
        and reason, and maybe a value."""
        if isinstance(stored, dict) and "code" not in stored:
            return {**stored, "code": None, "missing": None, "thing": None}
        return stored


class KeptReference(RemovedReference):
    """A reference that names nothing, and stays."""

    value: str | None = Field(
        default=None, description="Null when it is too long for an id."
    )


class MigrationReport(BaseModel):
    """What the last update of LedFx changed in the config."""

    from_version: int = Field(alias="from", description="The old schema version.")
    to_version: int = Field(alias="to", description="The new schema version.")
    created_at: AwareDatetime = Field(description="It tells one report from another.")
    backup: str | None = Field(
        description="The file, beside config.json, that holds the old config."
    )
    acknowledged: bool = Field(description="Whether the user has seen it.")
    ids: ChangedIds
    renamed: list[RenamedThing]
    removed: list[RemovedReference]
    kept: list[KeptReference]

    @classmethod
    def of(
        cls, stored: StoredReport, reports: MigrationReports, *, acknowledged: bool
    ) -> Self:
        """The report, with its things as they are now. Raises ValidationError
        when the file held something else."""
        report = cls.model_validate(
            {**stored, "created_at": stored["created"], "acknowledged": acknowledged}
        )
        for entry in (*report.removed, *report.kept):
            if entry.thing is not None:
                _bring_up_to_date(entry.thing, stored, reports)
        return report


def _bring_up_to_date(
    thing: ReportedThing, stored: StoredReport, reports: MigrationReports
) -> None:
    """Give thing the id and the name that it has now."""
    kind = "venue" if thing.kind == "pad_set" else thing.kind
    current = reports.current(stored["ids"], kind, thing.id or "", thing.effect_id)
    thing.id = None if current is None else current.id
    thing.name = None if current is None else current.name


class MigrationReportUpdate(BaseModel):
    """PATCH /system/migration-report."""

    model_config = ConfigDict(extra="forbid", strict=True)

    acknowledged: Literal[True]
