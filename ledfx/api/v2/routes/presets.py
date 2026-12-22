"""v2 presets: those of an effect type, and applying and saving them on a
virtual."""

from pydantic import ValidationError

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import PresetIdParam, VirtualIdParam
from ledfx.api.v2.models.plugins import (
    TypeId,
    checked_change,
    checked_config,
    registered_variant,
)
from ledfx.api.v2.models.presets import (
    Preset,
    PresetCreate,
    PresetRef,
    PresetUpdate,
    SavePreset,
    VirtualPreset,
)
from ledfx.api.v2.models.virtuals import EffectHistoryItem, shown_effect
from ledfx.configuration.models import Preset as StoredPreset
from ledfx.configuration.plugin import PluginConfig
from ledfx.errors import Conflict, ensure_writable
from ledfx.virtuals import stale_stored

router = Router(tag="presets")


@router.get("/effects/{effect_type}/presets")
async def list_presets(effect_type: TypeId, ledfx: LedFxDep) -> list[Preset]:
    """List the presets of an effect type.

    The built-in ones come first, starting with "reset": the type's defaults.
    """
    return [Preset.of(preset) for preset in ledfx.presets.presets_of(effect_type)]


@router.post("/effects/{effect_type}/presets", status=201)
async def create_preset(
    effect_type: TypeId, body: PresetCreate, ledfx: LedFxDep
) -> Preset:
    """Create a preset.

    config is checked against the type's settings. A name that another of the
    user's presets for this type has, ignoring case and surrounding spaces, is
    a 409, and so is one that would give it the id of another preset.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    ledfx.presets.ensure_effect_type(effect_type)
    variant = registered_variant("effect", effect_type)
    config = checked_config(variant, body.config, body.config)
    preset_id = ledfx.presets.create(effect_type, body.name, config)
    return Preset.of(ledfx.presets.get_or_raise(effect_type, preset_id))


@router.get("/effects/{effect_type}/presets/{preset_id}")
async def get_preset(
    effect_type: TypeId, preset_id: PresetIdParam, ledfx: LedFxDep
) -> Preset:
    """Get a preset."""
    return Preset.of(ledfx.presets.get_or_raise(effect_type, preset_id))


@router.patch("/effects/{effect_type}/presets/{preset_id}")
async def update_preset(
    effect_type: TypeId,
    preset_id: PresetIdParam,
    body: Partial[PresetUpdate],
    ledfx: LedFxDep,
) -> Preset:
    """Rename a preset, change its settings, or both.

    Its id stays the same. Only what is sent changes, all or nothing. A config
    object merges into the preset's settings: one that is left out keeps its
    value. To replace them all, send every setting, for example the whole config
    of the effect a virtual runs. The settings are checked against the type's;
    one the change leaves alone is kept even if it lies outside the bounds v2
    accepts in a request.

    409 for a built-in preset, for a name that another of the user's presets for
    this type has, and for a change of the settings while a stored one that is
    not sent has the wrong type.
    """
    ensure_writable(ledfx)  # safe mode answers before a 409 or a 404
    ledfx.presets.ensure_not_builtin(effect_type, preset_id)
    preset = ledfx.presets.get_or_raise(effect_type, preset_id)
    update = body.apply(StoredPreset(name=preset.name, config={}), view=StoredPreset)
    changed = {path[0] for path in body.changed}
    changes = None
    if "config" in changed:
        variant = registered_variant("effect", effect_type)
        stored = PluginConfig.model_validate(preset.config)
        changes = checked_change(variant, stored, update.config)
    ledfx.presets.update(
        effect_type,
        preset_id,
        name=update.name if "name" in changed else None,
        changes=changes,
    )
    return Preset.of(ledfx.presets.get_or_raise(effect_type, preset_id))


@router.delete("/effects/{effect_type}/presets/{preset_id}", status=204)
async def delete_preset(
    effect_type: TypeId, preset_id: PresetIdParam, ledfx: LedFxDep
) -> None:
    """Delete a preset. 409 for a built-in one."""
    ensure_writable(ledfx)  # safe mode answers before a 409 or a 404
    ledfx.presets.ensure_not_builtin(effect_type, preset_id)
    ledfx.presets.delete(effect_type, preset_id)


@router.get("/virtuals/{virtual_id}/presets")
async def list_virtual_presets(
    virtual_id: VirtualIdParam, ledfx: LedFxDep
) -> list[VirtualPreset]:
    """List the presets of the effect the virtual runs, and which is active.

    Empty when it runs no effect. More than one is active when presets have
    the same settings, and none after a setting was changed.
    """
    try:
        effect_type, running_config = ledfx.virtuals.running_effect(virtual_id)
    except Conflict:  # it runs none
        return []
    return [
        VirtualPreset.of_running(
            preset, active=ledfx.presets.is_shown_by(preset, running_config)
        )
        for preset in ledfx.presets.presets_of(effect_type)
    ]


@router.post("/virtuals/{virtual_id}/apply-preset")
async def apply_preset(
    virtual_id: VirtualIdParam, body: PresetRef, ledfx: LedFxDep
) -> EffectHistoryItem:
    """Start an effect with the settings of a preset.

    409 when the virtual can't run an effect, and when the effect type no
    longer takes a setting that the preset stores; nothing starts then.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    ledfx.virtuals.get_or_raise(virtual_id)
    registered_variant("effect", body.type)
    try:
        virtual = ledfx.presets.apply(virtual_id, body.type, body.preset_id)
    except ValidationError as err:
        raise stale_stored(err) from err
    return shown_effect(virtual)


@router.post("/virtuals/{virtual_id}/save-preset")
async def save_preset(
    virtual_id: VirtualIdParam, body: SavePreset, ledfx: LedFxDep
) -> Preset:
    """Save the running effect's settings as a preset of its type.

    It replaces the settings of the user's preset that has the name, ignoring
    case and surrounding spaces. 409 when the virtual runs no effect, and for a
    name that would give the preset the id of another one.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 409
    effect_type, _ = ledfx.virtuals.running_effect(virtual_id)
    ledfx.presets.ensure_no_builtin_has_id_of(effect_type, body.name)
    preset_id = ledfx.presets.save_running_effect(virtual_id, body.name)
    return Preset.of(ledfx.presets.get_or_raise(effect_type, preset_id))
