"""schema_version 11 -> 12: three effect types get names like all the others.

    multiBar       -> multi_bar
    pitchSpectrum  -> pitch_spectrum
    singleColor    -> single_color

The type is stored in the virtuals' current and remembered effects, the scenes,
the user presets and the filters of QLC+ listeners, and in the silence scene's
own file. What the steps before this one reported about user presets gets the
new names too, as a client looks the presets up by the type they have now.

An older LedFx that is run on a migrated file writes the old name again, beside
the new one. The old name can only come from there, so that entry was written
later, and wins.

What the step can't read stays, for validation to quarantine. A second time, it
changes nothing.
"""

from ledfx.configuration.migrations.report import MigrationReport

RawEntry = dict[str, object]

NEW_NAMES = {
    "multiBar": "multi_bar",
    "pitchSpectrum": "pitch_spectrum",
    "singleColor": "single_color",
}


def rename_effect_types(raw: RawEntry, report: MigrationReport) -> RawEntry:
    _rename_in(report)
    migrated = {**raw}
    virtuals = raw.get("virtuals")
    if isinstance(virtuals, list):
        migrated["virtuals"] = [_virtual(virtual) for virtual in virtuals]
    scenes = raw.get("scenes")
    if isinstance(scenes, dict):
        migrated["scenes"] = {key: _scene(scenes[key]) for key in scenes}
    user_presets = raw.get("user_presets")
    if isinstance(user_presets, dict):
        migrated["user_presets"] = _user_presets(user_presets)
    integrations = raw.get("integrations")
    if isinstance(integrations, list):
        migrated["integrations"] = [_integration(entry) for entry in integrations]
    return migrated


def recovery_with_new_type_names(snapshot: object) -> object:
    """What the silence scene keeps in its own file, to put back when the
    sound returns (ledfx.silence_scene), with the new names."""
    if not isinstance(snapshot, dict):
        return snapshot
    virtuals = snapshot.get("virtuals")
    if not isinstance(virtuals, dict):
        return snapshot
    renamed = {key: _with_new_name(virtuals[key], "effect_type") for key in virtuals}
    return {**snapshot, "virtuals": renamed}


def _rename_in(report: MigrationReport) -> None:
    """The paths in the report stay: they are those of the old file."""
    new_ids: dict[str, dict[str, str]] = {}
    for effect_type, changed in report.ids["user_presets"].items():
        new_type = NEW_NAMES.get(effect_type, effect_type)
        new_ids[new_type] = {**new_ids.get(new_type, {}), **changed}
    report.ids["user_presets"] = new_ids
    for entry in (*report.removed, *report.kept):
        thing = entry["thing"]
        if thing is not None and "effect_type" in thing:
            effect_type = thing["effect_type"]
            thing["effect_type"] = NEW_NAMES.get(effect_type, effect_type)


def _new_name(effect_type: object) -> object:
    if isinstance(effect_type, str):
        return NEW_NAMES.get(effect_type, effect_type)
    return effect_type


def _with_new_name(holder: object, key: str) -> object:
    """holder, with the new name of the effect type it has at key."""
    if not isinstance(holder, dict) or key not in holder:
        return holder
    return {**holder, key: _new_name(holder[key])}


def _virtual(virtual: object) -> object:
    if not isinstance(virtual, dict):
        return virtual
    migrated = {**virtual}
    if "last_effect" in virtual:
        migrated["last_effect"] = _new_name(virtual["last_effect"])
    if "effect" in virtual:
        migrated["effect"] = _with_new_name(virtual["effect"], "type")
    effects = virtual.get("effects")
    if isinstance(effects, dict):
        migrated["effects"] = _remembered(effects)
    return migrated


def _remembered(effects: RawEntry) -> RawEntry:
    """The effects a virtual had, by type."""
    kept = {key: effects[key] for key in effects if key not in NEW_NAMES}
    renamed = {
        NEW_NAMES[key]: _with_new_name(effects[key], "type")
        for key in effects
        if key in NEW_NAMES
    }
    return {**kept, **renamed}


def _scene(scene: object) -> object:
    if not isinstance(scene, dict) or not isinstance(scene.get("virtuals"), dict):
        return scene
    virtuals = scene["virtuals"]
    renamed = {key: _with_new_name(virtuals[key], "type") for key in virtuals}
    return {**scene, "virtuals": renamed}


def _user_presets(by_type: RawEntry) -> RawEntry:
    migrated = {**by_type}
    for old, new in NEW_NAMES.items():
        if old not in migrated:
            continue
        presets, others = migrated.pop(old), migrated.get(new)
        if isinstance(presets, dict) and isinstance(others, dict):
            migrated[new] = {**others, **presets}
        elif not isinstance(others, dict):
            migrated[new] = presets
    return migrated


def _integration(entry: object) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "qlc":
        return entry
    events = entry.get("data")
    if not isinstance(events, list):
        return entry
    return {**entry, "data": [_listener(event) for event in events]}


def _listener(event: object) -> object:
    match event:
        case [event_type, dict() as event_filter, active, payload]:
            renamed = _with_new_name(event_filter, "effect_type")
            return [event_type, renamed, active, payload]
        case _:
            return event
