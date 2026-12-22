"""The report of what the last update of LedFx changed in the config."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.configuration.migration_report import StoredReport
from ledfx.configuration.migrations.report import ReportedKind


class ChangedIds(BaseModel):
    """The new id of each thing by its old one. One that isn't here kept its id."""

    devices: dict[str, str]
    virtuals: dict[str, str]
    scenes: dict[str, str]
    playlists: dict[str, str]
    integrations: dict[str, str]
    venues: dict[str, str]
    user_presets: dict[str, dict[str, str]] = Field(description="By effect type.")


class RenamedThing(BaseModel):
    """A thing that got another name."""

    kind: ReportedKind
    id: str = Field(description="Its new id.")
    from_name: str = Field(alias="from")
    to_name: str = Field(alias="to")


class RemovedReference(BaseModel):
    """An entry, a reference or a value that is gone."""

    path: str = Field(description="Where it was in the old config.json.")
    reason: str


class KeptReference(BaseModel):
    """A reference that names nothing, and stays."""

    path: str = Field(description="Where it was in the old config.json.")
    reason: str
    value: str | None = Field(
        default=None, description="Null when it is too long for an id."
    )


class MigrationReport(BaseModel):
    """What the last update of LedFx changed in the config."""

    from_version: int = Field(alias="from", description="The old schema version.")
    to_version: int = Field(alias="to", description="The new schema version.")
    created: str = Field(
        description="When, in ISO 8601. It tells one report from another."
    )
    backup: str | None = Field(
        description="The file, beside config.json, that holds the old config."
    )
    acknowledged: bool = Field(description="Whether the user has seen it.")
    ids: ChangedIds
    renamed: list[RenamedThing]
    removed: list[RemovedReference]
    kept: list[KeptReference]

    @classmethod
    def of(cls, stored: StoredReport, *, acknowledged: bool) -> Self:
        """Raises ValidationError when the file held something else."""
        return cls.model_validate({**stored, "acknowledged": acknowledged})


class MigrationReportUpdate(BaseModel):
    """PATCH /system/migration-report."""

    model_config = ConfigDict(extra="forbid", strict=True)

    acknowledged: Literal[True]
