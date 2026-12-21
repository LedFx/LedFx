"""Ordered, pure config migrations.

Each step maps the raw ``config.json`` dict of one schema version to the next.
Steps never touch the registry, models or disk, so they can run on imports,
at load time and in tests alike.
"""

import copy
from collections.abc import Callable

from ledfx.configuration.migrations.legacy import legacy_to_v1
from ledfx.configuration.migrations.real_strobe import keep_real_strobe_trigger
from ledfx.configuration.migrations.v2 import v1_to_v2
from ledfx.configuration.migrations.v3 import v2_to_v3
from ledfx.configuration.migrations.v4 import v3_to_v4
from ledfx.configuration.migrations.v5 import v4_to_v5

Migration = Callable[[dict[str, object]], dict[str, object]]

# (target schema_version, step). Append only; never edit a released step.
MIGRATIONS: list[tuple[int, Migration]] = [
    (1, legacy_to_v1),
    (2, v1_to_v2),
    (3, v2_to_v3),
    (4, v3_to_v4),
    (5, v4_to_v5),
    (6, keep_real_strobe_trigger),
]
CURRENT_SCHEMA_VERSION = MIGRATIONS[-1][0]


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
    raw: dict[str, object], from_version: int | None = None
) -> dict[str, object]:
    """Apply every step newer than the file's version to a deep copy of raw."""
    version = schema_version_of(raw) if from_version is None else from_version
    data = copy.deepcopy(raw)
    for target, step in MIGRATIONS:
        if target > version:
            data = step(data)
            data["schema_version"] = target
    return data
