"""v2: a virtual's running effect and its effect history."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import VirtualIdParam
from ledfx.api.v2.models.plugins import (
    TypeId,
    checked_change,
    checked_config,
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
from ledfx.configuration.plugin import PluginConfig
from ledfx.errors import ensure_writable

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
    the type's checks). With restore_after_s the current effect comes back after
    that many seconds (409 if the virtual is being streamed to), and so do the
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
    with ledfx.virtuals.noting_switched_off() as switched_off:
        virtual = ledfx.virtuals.set_effect(
            virtual_id, body.type, config, fallback=body.restore_after_s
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
    accepts in a request. A colour
    change on an effect that blends colours restarts it, so it fades in.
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

    The virtual keeps its pause state.
    """
    return shown_effect(ledfx.virtuals.reset_effect(virtual_id), ledfx.effects)


@router.get("/virtuals/{virtual_id}/effect-history")
async def list_effect_history(
    virtual_id: VirtualIdParam, ledfx: LedFxDep
) -> list[EffectHistoryItem]:
    """List the settings the virtual last used for each effect type."""
    return [
        effect_state(type_id, config.as_dict(mode="json"), ledfx.effects)
        for type_id, config in ledfx.virtuals.effect_history(virtual_id)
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
