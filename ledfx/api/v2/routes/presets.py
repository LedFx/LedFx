"""v2 presets: those of an effect type, and applying and saving them on a
virtual."""

from typing import TYPE_CHECKING

from pydantic import ValidationError

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import PresetIdParam, VirtualIdParam
from ledfx.api.v2.models.plugins import (
    PartName,
    TypeId,
    checked_change,
    checked_config,
    checked_parts,
    effect_variant,
)
from ledfx.api.v2.models.presets import (
    Preset,
    PresetCreate,
    PresetRef,
    PresetUpdate,
    SavePreset,
    VirtualPreset,
)
from ledfx.api.v2.models.virtuals import EffectStarted
from ledfx.configuration.models import Preset as StoredPreset
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.presets import look_of_running
from ledfx.errors import Conflict, ensure_writable
from ledfx.events import Resource
from ledfx.virtuals import stale_stored

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="presets")


def _shown(ledfx: "LedFxCore", effect_id: str, preset_id: str) -> Preset:
    preset = ledfx.presets.get_or_raise(effect_id, preset_id)
    return Preset.of(preset, ledfx.effects)


@router.get("/effects/{effect_id}/presets")
async def list_presets(effect_id: TypeId, ledfx: LedFxDep) -> list[Preset]:
    """List the presets of an effect type.

    The built-in ones come first, starting with "reset": the type's defaults.
    """
    return [
        Preset.of(preset, ledfx.effects)
        for preset in ledfx.presets.presets_of(effect_id)
    ]


@router.post("/effects/{effect_id}/presets", status=201)
async def create_preset(
    effect_id: TypeId, body: PresetCreate, ledfx: LedFxDep
) -> Preset:
    """Create a preset.

    config is checked against the type's settings, and so is that of each of parts. A
    name that another of the user's presets for this type has, ignoring case and
    surrounding spaces, is a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    ledfx.presets.ensure_effect_type(effect_id)
    variant = effect_variant(effect_id, ledfx.effects)
    config = checked_config(variant, body.config, body.config)
    parts = checked_parts(body.parts, effect_id, ledfx.effects)
    preset_id = ledfx.presets.create(effect_id, body.name, config, parts=parts)
    return _shown(ledfx, effect_id, preset_id)


@router.get("/effects/{effect_id}/presets/{preset_id}")
async def get_preset(
    effect_id: TypeId, preset_id: PresetIdParam, ledfx: LedFxDep
) -> Preset:
    """Get a preset."""
    return _shown(ledfx, effect_id, preset_id)


@router.patch("/effects/{effect_id}/presets/{preset_id}")
async def update_preset(
    effect_id: TypeId,
    preset_id: PresetIdParam,
    body: Partial[PresetUpdate],
    ledfx: LedFxDep,
) -> Preset:
    """Rename a preset, change its settings or its parts.

    Its id stays the same. Only what is sent changes, all or nothing. A config
    object merges into the preset's settings: one that is left out keeps its
    value. To replace them all, send every setting, for example the whole config
    of the effect a virtual runs. The settings are checked against the type's;
    one the change leaves alone is kept even if it lies outside the bounds v2
    accepts in a request. parts replaces all that it has: {} is for none.

    409 for a built-in preset, for a name that another of the user's presets for
    this type has, and for a change of the settings while a stored one that is
    not sent has the wrong type.
    """
    ensure_writable(ledfx)  # safe mode answers before a 409 or a 404
    ledfx.presets.ensure_not_builtin(effect_id, preset_id)
    preset = ledfx.presets.get_or_raise(effect_id, preset_id)
    update = body.apply(StoredPreset(name=preset.name, config={}), view=StoredPreset)
    changed = {path[0] for path in body.changed}
    changes = None
    if "config" in changed:
        variant = effect_variant(effect_id, ledfx.effects)
        stored = PluginConfig.model_validate(preset.config)
        changes = checked_change(variant, stored, update.config)
    parts = None
    if "parts" in changed and update.parts is not None:
        parts = checked_parts(update.parts, effect_id, ledfx.effects)
    ledfx.presets.update(
        effect_id,
        preset_id,
        name=update.name if "name" in changed else None,
        changes=changes,
        parts=parts,
    )
    return _shown(ledfx, effect_id, preset_id)


@router.delete("/effects/{effect_id}/presets/{preset_id}", status=204)
async def delete_preset(
    effect_id: TypeId, preset_id: PresetIdParam, ledfx: LedFxDep
) -> None:
    """Delete a preset. 409 for a built-in one."""
    ledfx.presets.delete(effect_id, preset_id)


@router.get("/virtuals/{virtual_id}/presets")
async def list_virtual_presets(
    virtual_id: VirtualIdParam, ledfx: LedFxDep, part: PartName | None = None
) -> list[VirtualPreset]:
    """List the presets of the effect the virtual runs, and which is active.

    With part, those of the effect that it runs itself there. Empty when there is none.
    More than one is active when presets have the same settings, and none after a setting
    was changed.
    """
    ledfx.derived_changes.look_at(Resource.PRESET)  # they show active
    try:
        effect = ledfx.virtuals.running(virtual_id, part)
    except Conflict:  # there is none
        return []
    look = look_of_running(effect)
    return [
        VirtualPreset.of_running(
            preset,
            ledfx.effects,
            active=ledfx.presets.is_shown_by(preset, look),
        )
        for preset in ledfx.presets.presets_of(effect.type)
    ]


@router.post("/virtuals/{virtual_id}/apply-preset")
async def apply_preset(
    virtual_id: VirtualIdParam, body: PresetRef, ledfx: LedFxDep
) -> EffectStarted:
    """Start an effect with the settings and the parts of a preset.

    A built-in preset has no parts: the virtual keeps those it has. With part, the
    running effect runs the preset itself there, as with PUT …/effect/parts/{part}.

    409 when the virtual can't run an effect, and when the effect type no
    longer takes a setting that the preset stores; nothing starts then.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    ledfx.virtuals.get_or_raise(virtual_id)
    effect_variant(body.type, ledfx.effects)
    try:
        with ledfx.virtuals.noting_switched_off() as switched_off:
            if body.part is None:
                virtual = ledfx.presets.apply(virtual_id, body.type, body.preset_id)
            else:
                virtual = ledfx.presets.apply_to_part(
                    virtual_id, body.part, body.type, body.preset_id
                )
    except ValidationError as err:
        raise stale_stored(err) from err
    return EffectStarted.on(virtual, ledfx.effects, switched_off)


@router.post("/virtuals/{virtual_id}/save-preset")
async def save_preset(
    virtual_id: VirtualIdParam, body: SavePreset, ledfx: LedFxDep
) -> Preset:
    """Save the running effect's settings and parts as a preset of its type.

    With part, those of the effect that it runs itself there. It replaces the settings of
    the user's preset that has the name, ignoring case and surrounding spaces. 409 when
    the virtual runs no effect, and with type when it runs one of another type.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 409
    effect = ledfx.virtuals.running(virtual_id, body.part, of_type=body.type)
    preset_id = ledfx.presets.save_running_effect(virtual_id, body.name, part=body.part)
    return _shown(ledfx, effect.type, preset_id)
