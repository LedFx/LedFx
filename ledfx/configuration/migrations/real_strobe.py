"""schema_version 5 -> 6: Real Strobe effects saved before the trigger selector
keep firing their bass strobe on volume beats.

The bass strobe's trigger became a setting, bass_strobe_trigger, whose default
for new effects is "tempo beat". Saved effect configs are full dumps of the
effect's settings, so a Real Strobe config without the key was saved before the
setting existed. The step writes the old behaviour, "volume beat", into it:
in the virtuals' current and remembered effects, the scenes and the user
presets.

The step is idempotent: a config that has the key is left alone, so a file with
no schema_version, which runs every step, keeps what it stores.
"""

REAL_STROBE = "real_strobe"
TRIGGER_KEY = "bass_strobe_trigger"
SAVED_TRIGGER = "volume beat"


def _with_saved_trigger(holder: object, key: str = "config") -> object:
    """A {key: config} holder with the saved trigger added to its config when
    the config lacks one; anything else unchanged. A holder without the key
    runs on the defaults, so its config is an empty one."""
    if not isinstance(holder, dict):
        return holder
    config = holder.get(key, {})
    if not isinstance(config, dict) or TRIGGER_KEY in config:
        return holder
    return {**holder, key: {**config, TRIGGER_KEY: SAVED_TRIGGER}}


def _effect(entry: object) -> object:
    """An {type, config} entry: only Real Strobe gets the trigger."""
    if isinstance(entry, dict) and entry.get("type") == REAL_STROBE:
        return _with_saved_trigger(entry)
    return entry


def _virtual(virtual: object) -> object:
    if not isinstance(virtual, dict):
        return virtual
    out = {**virtual}
    if "effect" in out:
        out["effect"] = _effect(out["effect"])
    effects = out.get("effects")
    if isinstance(effects, dict):
        out["effects"] = {k: _effect(v) for k, v in effects.items()}
    return out


def _scene(scene: object) -> object:
    if not isinstance(scene, dict):
        return scene
    virtuals = scene.get("virtuals")
    if not isinstance(virtuals, dict):
        return scene
    # A scene skips an entry without a config: one must not get a config here.
    return {
        **scene,
        "virtuals": {
            k: _effect(v) if isinstance(v, dict) and "config" in v else v
            for k, v in virtuals.items()
        },
    }


def keep_real_strobe_trigger(raw: dict[str, object]) -> dict[str, object]:
    out = {**raw}
    virtuals = raw.get("virtuals")
    if isinstance(virtuals, list):
        out["virtuals"] = [_virtual(v) for v in virtuals]
    scenes = raw.get("scenes")
    if isinstance(scenes, dict):
        out["scenes"] = {k: _scene(v) for k, v in scenes.items()}
    user_presets = raw.get("user_presets")
    if isinstance(user_presets, dict):
        # user_presets.<effect type>.<preset id> = {name, config}
        presets = user_presets.get(REAL_STROBE)
        if isinstance(presets, dict):
            out["user_presets"] = {
                **user_presets,
                REAL_STROBE: {k: _with_saved_trigger(v) for k, v in presets.items()},
            }
    return out


def recovery_with_saved_trigger(snapshot: object) -> object:
    """What the silence scene keeps in its own file, to put back when the
    sound returns (ledfx.silence_scene), with the trigger in the Real Strobes
    that lack one."""
    virtuals = snapshot.get("virtuals") if isinstance(snapshot, dict) else None
    if not isinstance(snapshot, dict) or not isinstance(virtuals, dict):
        return snapshot
    return {
        **snapshot,
        "virtuals": {
            virtual_id: _with_saved_trigger(saved, "effect_config")
            if isinstance(saved, dict) and saved.get("effect_type") == REAL_STROBE
            else saved
            for virtual_id, saved in virtuals.items()
        },
    }
