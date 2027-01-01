"""v2: a virtual's running effect and its effect history."""

from typing import TYPE_CHECKING

from pydantic import BaseModel

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import VirtualIdParam
from ledfx.api.v2.models.plugins import (
    EffectPartBody,
    EffectPartState,
    PartName,
    TypeId,
    checked_change,
    checked_config,
    checked_part,
    checked_parts,
    effect_state,
    effect_variant,
)
from ledfx.api.v2.models.virtuals import (
    EffectHistoryItem,
    EffectPatch,
    EffectPut,
    EffectStarted,
    current_effect,
    shown_effect,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.plugin import PluginConfig
from ledfx.errors import Conflict, ensure_writable

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="virtuals")


@router.get("/virtuals/{virtual_id}/effect")
async def get_virtual_effect(
    virtual_id: VirtualIdParam, ledfx: LedFxDep
) -> EffectHistoryItem | None:
    """Get the virtual's effect: its type and settings, or null.

    A stored effect whose type is no longer registered shows as an
    UnknownPlugin (available: false); it cannot run.
    """
    return current_effect(ledfx.virtuals.get_or_raise(virtual_id), ledfx.effects)


@router.put("/virtuals/{virtual_id}/effect")
async def replace_virtual_effect(
    virtual_id: VirtualIdParam, body: EffectPut, ledfx: LedFxDep
) -> EffectStarted:
    """Start an effect.

    config is checked against the type's settings; without it the settings
    this virtual last used for the type apply (409 if they no longer pass
    the type's checks). Without parts, it has those that it had last here: send {} for
    none. With restore_after_s the current effect comes back after that many seconds (409 if the virtual is being streamed to), and so do the
    virtuals that it paused to get their pixels: those in switched_off. Starting an
    effect makes the virtual active.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    ledfx.virtuals.get_or_raise(virtual_id)
    variant = effect_variant(body.type, ledfx.effects)
    config = None
    if body.config is not None:
        config = PluginConfig.model_validate(
            checked_config(variant, body.config, body.config)
        )
    parts = None
    if body.parts is not None:
        parts = checked_parts(body.parts, body.type, ledfx.effects)
    with ledfx.virtuals.noting_switched_off() as switched_off:
        virtual = ledfx.virtuals.set_effect(
            virtual_id,
            body.type,
            config,
            parts=parts,
            fallback=body.restore_after_s,
            transition=body.transition,
        )
    return EffectStarted.on(virtual, ledfx.effects, switched_off)


@router.patch("/virtuals/{virtual_id}/effect")
async def update_virtual_effect(
    virtual_id: VirtualIdParam, body: EffectPatch, ledfx: LedFxDep
) -> EffectHistoryItem:
    """Change some settings of the running effect.

    With type, it is a 409 and nothing changes when another effect runs, or
    none: a client that edits the effect it last read can't change one that
    started meanwhile. While a temporary effect runs, that is the one changed.
    The settings are checked against the running effect's type. A setting
    the change leaves alone is kept even if it lies outside the bounds v2
    accepts in a request. A color
    change on an effect that blends colors restarts it, so it fades in.
    A restart keeps the virtual's pause state.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404, a 409 or a 422
    type_id, config = ledfx.virtuals.running_effect_as_stored(
        virtual_id, of_type=body.type
    )
    variant = effect_variant(type_id, ledfx.effects)
    patch = checked_change(variant, config, body.config)
    return shown_effect(
        ledfx.virtuals.patch_effect(
            virtual_id, PluginConfig.model_validate(patch), type_id=type_id
        ),
        ledfx.effects,
    )


@router.delete("/virtuals/{virtual_id}/effect", status=204)
async def delete_virtual_effect(virtual_id: VirtualIdParam, ledfx: LedFxDep) -> None:
    """Stop the effect. Its settings stay in the history."""
    ledfx.virtuals.clear_effect(virtual_id)


@router.post("/virtuals/{virtual_id}/effect/randomize")
async def randomize_effect(
    virtual_id: VirtualIdParam, ledfx: LedFxDep
) -> EffectHistoryItem:
    """Give the running effect random settings (brightness stays)."""
    return shown_effect(ledfx.virtuals.randomize_effect(virtual_id), ledfx.effects)


@router.post("/virtuals/{virtual_id}/effect/reset")
async def reset_effect(
    virtual_id: VirtualIdParam, ledfx: LedFxDep
) -> EffectHistoryItem:
    """Restart the running effect with its default settings.

    The virtual keeps its pause state, and the effect its parts.
    """
    return shown_effect(ledfx.virtuals.reset_effect(virtual_id), ledfx.effects)


@router.get("/virtuals/{virtual_id}/effect/parts/{part}", errors=(Conflict,))
async def get_virtual_effect_part(
    virtual_id: VirtualIdParam, part: PartName, ledfx: LedFxDep
) -> EffectPartState | None:
    """Get an effect that the virtual's effect runs itself, or null.

    A Blender can run its mask, foreground and background itself. 404 when the effect
    has no such part, 409 when the virtual runs none.
    """
    return _shown_part(ledfx, virtual_id, part)


@router.put("/virtuals/{virtual_id}/effect/parts/{part}")
async def replace_virtual_effect_part(
    virtual_id: VirtualIdParam, part: PartName, body: EffectPartBody, ledfx: LedFxDep
) -> EffectPartState | None:
    """Have the virtual's effect run another one itself.

    It takes the place of the part before it. The effect goes on, without a transition.
    Settings left out take their defaults. 422 for an effect that can't be a part: any
    with usable_as_part in GET /schemas/effect can, and those of
    GET /schemas/effect_part.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    effect = ledfx.virtuals.effect_with_part(virtual_id, part)
    chosen = checked_part(body, part, effect.type, ledfx.effects)
    ledfx.virtuals.set_part(virtual_id, part, chosen)
    return _shown_part(ledfx, virtual_id, part)


@router.patch("/virtuals/{virtual_id}/effect/parts/{part}")
async def update_virtual_effect_part(
    virtual_id: VirtualIdParam, part: PartName, body: EffectPatch, ledfx: LedFxDep
) -> EffectPartState | None:
    """Change some settings of an effect that the virtual's effect runs itself.

    As for the effect itself: with type, it is a 409 when the part is another effect.
    A change of color doesn't fade.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404, a 409 or a 422
    running = ledfx.virtuals.running(virtual_id, part, of_type=body.type)
    variant = effect_variant(running.type, ledfx.effects)
    patch = checked_change(variant, running.stored_config, body.config)
    ledfx.virtuals.patch_part(
        virtual_id, part, PluginConfig.model_validate(patch), type_id=running.type
    )
    return _shown_part(ledfx, virtual_id, part)


@router.delete("/virtuals/{virtual_id}/effect/parts/{part}", status=204)
async def delete_virtual_effect_part(
    virtual_id: VirtualIdParam, part: PartName, ledfx: LedFxDep
) -> None:
    """Take a part away.

    A Blender without one of its parts is dark.
    """
    ledfx.virtuals.set_part(virtual_id, part, None)


def _shown_part(
    ledfx: "LedFxCore", virtual_id: VirtualId, name: str
) -> BaseModel | None:
    part = ledfx.virtuals.effect_with_part(virtual_id, name).to_store().parts.get(name)
    return part and effect_state(part.type, part.config, ledfx.effects)


@router.get("/virtuals/{virtual_id}/effect-history")
async def list_effect_history(
    virtual_id: VirtualIdParam, ledfx: LedFxDep
) -> list[EffectHistoryItem]:
    """List the settings the virtual last used for each effect type."""
    return [
        effect_state(type_id, stored.config, ledfx.effects, stored.parts)
        for type_id, stored in ledfx.virtuals.effect_history(virtual_id)
    ]


@router.delete("/virtuals/{virtual_id}/effect-history/{effect_id}", status=204)
async def delete_effect_history(
    virtual_id: VirtualIdParam, effect_id: TypeId, ledfx: LedFxDep
) -> None:
    """Forget an effect type's settings, stopping it if it is running.

    404 for a type the virtual has neither stored nor running."""
    ledfx.virtuals.delete_effect_history(virtual_id, effect_id)


@router.post("/virtuals/{virtual_id}/restore-effect", status=204)
async def restore_effect(virtual_id: VirtualIdParam, ledfx: LedFxDep) -> None:
    """End a temporary (restore_after_s) effect now: the previous one comes back.

    So do the virtuals that it paused to get their pixels, unless somebody
    changed them meanwhile. 204 also when no temporary effect runs.
    """
    ledfx.virtuals.fire_fallback(virtual_id)
