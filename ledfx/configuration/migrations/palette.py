"""The step to the palette: saved colours and gradients get ids.

Until now each was a name with a value, and an effect kept only the value: a
change of a saved gradient changed no light. From this version a saved one is
an entry with an id, a name and a value, and a colour or gradient setting may
hold that id instead of a value (ledfx.palette).

The step:
1. Gives every saved colour and gradient an id. Names stay as they are, also
   two that differ only in capitals.
2. Makes each gradient setting that equals a gradient of the user's own refer
   to it. Of two equal ones the first in the file is taken, and the report says
   so. A colour stays a value: an equal one is too often chance.
3. Makes each gradient setting that has the name of a built-in gradient refer
   to that. (LedFx never stored the name of a user's own.)
4. Removes "gradient_name", which an effect kept beside its gradient.

What it can't read stays, for validation to quarantine. A second time, it
changes nothing.
"""

import copy
from collections.abc import Iterator

from ledfx.color import LEDFX_GRADIENT_IDS
from ledfx.configuration.migrations.new_ids import computed_id
from ledfx.configuration.migrations.report import Cause, MigrationReport
from ledfx.ids import IdKind, is_id

RawEntry = dict[str, object]


def give_the_palette_ids(raw: RawEntry, report: MigrationReport) -> RawEntry:
    migrated = copy.deepcopy(raw)
    _give_ids(migrated, "user_colors", IdKind.COLOR)
    _give_ids(migrated, "user_gradients", IdKind.GRADIENT)
    ids_by_text = {**_ids_by_value(migrated, report), **LEDFX_GRADIENT_IDS}
    for settings in _effect_settings(migrated):
        settings.pop("gradient_name", None)
        gradient = settings.get("gradient")
        if isinstance(gradient, str) and gradient in ids_by_text:
            settings["gradient"] = ids_by_text[gradient]
    return migrated


def _give_ids(raw: RawEntry, section: str, kind: IdKind) -> None:
    stored = raw.get(section)
    if not isinstance(stored, dict):
        return
    taken = {key for key in stored if is_id(kind, key)}
    by_id: RawEntry = {}
    for key, value in stored.items():
        if is_id(kind, key) and isinstance(value, dict):
            by_id[key] = value
            continue
        entry_id = computed_id(kind, key, taken)
        taken.add(entry_id)
        by_id[entry_id] = {"name": key, "value": value}
    raw[section] = by_id


def _ids_by_value(raw: RawEntry, report: MigrationReport) -> dict[str, str]:
    """The id of the user's gradient that has a value, by that value."""
    first_with: dict[str, RawEntry] = {}
    ids: dict[str, str] = {}
    for entry_id, entry in _dicts(raw.get("user_gradients")):
        value = entry.get("value")
        if not isinstance(value, str):
            continue
        if value in first_with:
            report.add_kept(
                f"user_gradients.{entry.get('name')}",
                Cause(
                    "equal_gradient",
                    "It equals another saved gradient, which lights refer to now",
                ),
                {"kind": "gradient", "id": entry_id},
                str(first_with[value].get("name")),
            )
            continue
        first_with[value] = entry
        ids[value] = entry_id
    return ids


def _effect_settings(raw: RawEntry) -> Iterator[RawEntry]:
    """The settings of every stored effect."""
    virtuals = raw.get("virtuals")
    for virtual in virtuals if isinstance(virtuals, list) else []:
        if isinstance(virtual, dict):
            yield from _config_of(virtual.get("effect"))
            for _type, effect in _dicts(virtual.get("effects")):
                yield from _config_of(effect)
    for _scene_id, scene in _dicts(raw.get("scenes")):
        for _virtual_id, effect in _dicts(scene.get("virtuals")):
            yield from _config_of(effect)
    for _type, presets in _dicts(raw.get("user_presets")):
        for _preset_id, preset in _dicts(presets):
            yield from _config_of(preset)


def _config_of(holder: object) -> Iterator[RawEntry]:
    if isinstance(holder, dict) and isinstance(holder.get("config"), dict):
        yield holder["config"]


def _dicts(holder: object) -> Iterator[tuple[str, RawEntry]]:
    """The items of a dict that are dicts themselves."""
    if isinstance(holder, dict):
        for key, value in holder.items():
            if isinstance(value, dict):
                yield key, value
