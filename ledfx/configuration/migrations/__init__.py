"""Ordered, pure config migrations.

Each step maps the raw ``config.json`` dict of one schema version to the next.
Steps never touch the registry, models or disk, so they can run on imports,
at load time and in tests alike.
"""

import copy
from collections.abc import Callable
from dataclasses import dataclass

from ledfx.configuration.migrations.beats_with_beatnn import (
    OFFERED_SINCE,
    find_beats_with_beatnn,
)
from ledfx.configuration.migrations.blender_parts import give_blenders_parts
from ledfx.configuration.migrations.dark_when_a_light_stops import (
    go_dark_when_a_light_stops,
)
from ledfx.configuration.migrations.dmx_mapping_ids import give_dmx_mappings_ids
from ledfx.configuration.migrations.effect_type_names import rename_effect_types
from ledfx.configuration.migrations.govee_segments import fit_govee_segments
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.hyperhdr_limit import (
    give_long_hyperhdr_lights_dnrgb,
)
from ledfx.configuration.migrations.leftover_blender_lights import (
    take_in_leftover_lights,
)
from ledfx.configuration.migrations.legacy import legacy_to_v1
from ledfx.configuration.migrations.new_ids import give_new_ids
from ledfx.configuration.migrations.no_default_yes_to_updates import (
    forget_the_default_yes_to_updates,
)
from ledfx.configuration.migrations.opc_sync_mode import keep_opc_on_udp
from ledfx.configuration.migrations.palette import give_the_palette_ids
from ledfx.configuration.migrations.qlc_effect_types import name_effects_by_type
from ledfx.configuration.migrations.real_strobe import keep_real_strobe_trigger
from ledfx.configuration.migrations.report import MigrationReport, where_it_failed
from ledfx.configuration.migrations.song_moments import give_ledfx_the_song_moments
from ledfx.configuration.migrations.v2 import v1_to_v2
from ledfx.configuration.migrations.v3 import v2_to_v3
from ledfx.configuration.migrations.v4 import v3_to_v4
from ledfx.configuration.migrations.v5 import v4_to_v5

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "MIGRATIONS",
    "run_migrations",
    "schema_version_of",
    "schema_version_on_disk",
    "where_it_failed",
]

RawConfig = dict[str, object]


@dataclass(frozen=True)
class Step:
    """A step to schema version `to` that has nothing to report. With older_than, it
    leaves a file alone that had that version, or a newer one, before any step ran."""

    to: int
    migrate: Callable[[RawConfig], RawConfig]
    older_than: int | None = None

    def run(
        self, raw: RawConfig, _report: MigrationReport, from_version: int
    ) -> RawConfig:
        if self.older_than is not None and from_version >= self.older_than:
            return raw
        return self.migrate(raw)


@dataclass(frozen=True)
class ReportingStep:
    """A step to schema version `to` that says what it changed."""

    to: int
    migrate: Callable[[RawConfig, MigrationReport], RawConfig]

    def run(
        self, raw: RawConfig, report: MigrationReport, _from_version: int
    ) -> RawConfig:
        return self.migrate(raw, report)


# Append only; never edit a released step.
MIGRATIONS: list[Step | ReportingStep] = [
    Step(1, legacy_to_v1),
    Step(2, v1_to_v2),
    Step(3, v2_to_v3),
    Step(4, v3_to_v4),
    Step(5, v4_to_v5),
    Step(6, keep_real_strobe_trigger),
    ReportingStep(7, fit_govee_segments),
    ReportingStep(8, give_the_palette_ids),
    Step(9, give_dmx_mappings_ids),
    Step(10, name_effects_by_type),
    ReportingStep(11, give_new_ids),
    ReportingStep(12, rename_effect_types),
    ReportingStep(13, give_devices_hubs),
    Step(14, keep_opc_on_udp),
    ReportingStep(15, give_ledfx_the_song_moments),
    ReportingStep(16, give_long_hyperhdr_lights_dnrgb),
    ReportingStep(17, go_dark_when_a_light_stops),
    Step(18, forget_the_default_yes_to_updates),
    ReportingStep(19, give_blenders_parts),
    ReportingStep(20, take_in_leftover_lights),
    Step(21, find_beats_with_beatnn, older_than=OFFERED_SINCE),
]
CURRENT_SCHEMA_VERSION = MIGRATIONS[-1].to


def schema_version_of(raw: dict[str, object]) -> int:
    """Return the file's schema_version, treating anything but a plain int as 0."""
    version = raw.get("schema_version")
    if isinstance(version, int) and not isinstance(version, bool):
        return version
    return 0


def schema_version_on_disk(raw: dict[str, object]) -> int:
    """The schema_version to migrate config.json from: 0, the oldest, when an
    older LedFx wrote the file last. LedFx 2.1.9 keeps a schema_version it
    finds there, and writes its own formats beside it. It also writes "hosts",
    which LedFx no longer does since it has schema versions."""
    if "hosts" in raw:
        return 0
    return schema_version_of(raw)


def run_migrations(
    raw: RawConfig,
    from_version: int | None = None,
    report: MigrationReport | None = None,
) -> RawConfig:
    """Apply every step newer than the file's version to a deep copy of raw.
    What the steps say they changed goes into report."""
    version = schema_version_of(raw) if from_version is None else from_version
    if report is None:
        report = MigrationReport()
    data = copy.deepcopy(raw)
    for step in MIGRATIONS:
        if step.to > version:
            data = step.run(data, report, version)
            data["schema_version"] = step.to
    return data
