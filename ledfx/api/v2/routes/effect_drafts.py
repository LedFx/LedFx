"""Effects that are being made: shown on a light, and changed while they run."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.effect_drafts import (
    EffectDraft,
    EffectDraftCreate,
    EffectDraftSave,
    EffectDraftUpdate,
)
from ledfx.api.v2.models.effects import (
    ChangedEffect,
    UnavailableEffect,
    shown_change,
)
from ledfx.api.v2.models.ids import DraftIdParam
from ledfx.api.v2.routes.effects import checked
from ledfx.drafts import Draft, DraftChanges, EffectOnLight
from ledfx.effect_builder.program import pictures_to_have
from ledfx.errors import NotFound

router = Router(tag="effects")


async def _shown(draft: Draft, ledfx: LedFxDep) -> EffectDraft:
    missing = await ledfx.pictures.missing(pictures_to_have(draft.description))
    return EffectDraft.of(draft, missing)


@router.get("/effect-drafts")
async def list_effect_drafts(ledfx: LedFxDep) -> list[EffectDraft]:
    """List the effects that are being made."""
    drafts = ledfx.drafts.all()
    used = {src for draft in drafts for src in pictures_to_have(draft.description)}
    missing = await ledfx.pictures.missing(used)
    return [EffectDraft.of(draft, missing) for draft in drafts]


@router.post("/effect-drafts", status=201, errors=[NotFound])
async def create_effect_draft(body: EffectDraftCreate, ledfx: LedFxDep) -> EffectDraft:
    """Start an effect, on a light if one is given.

    The light shows the draft in place of its own effect, which goes on when the
    draft leaves. For everybody else the light stays as it is, and nothing of a draft
    is ever stored. Without a light, only subscribe_draft_preview shows it, in the
    shape that is given. The draft leaves the light when somebody operates that, or when
    another light needs its pixels: light_lost says why. A light that is switched off
    stays dark (light_lost is "off"); one that has no effect shows the draft. What
    LedFx starts by itself meanwhile, such as the next scene of a playlist, shows
    after the draft.

    A draft ends duration_s seconds after the last PATCH that was accepted. There
    can be 8.

    404 for an unknown light or saved effect. 409 for a light that is streamed to or
    has no pixels. 422 as when saving a
    definition, and when the light can't draw it in time.
    """
    like = body.as_on_light
    draft = await ledfx.drafts.create(
        checked(body.definition, ledfx.effects),
        duration_s=body.duration_s,
        name=body.name,
        effect_id=body.effect_id,
        virtual_id=body.virtual_id,
        shape=body.shape.as_shape() if body.shape else None,
        sound=body.sound,
        as_on_light=EffectOnLight(like.virtual_id, like.type) if like else None,
    )
    return await _shown(draft, ledfx)


@router.get("/effect-drafts/{draft_id}")
async def get_effect_draft(draft_id: DraftIdParam, ledfx: LedFxDep) -> EffectDraft:
    """Get a draft, and how it runs."""
    return await _shown(ledfx.drafts.get_or_raise(draft_id), ledfx)


@router.patch("/effect-drafts/{draft_id}")
async def update_effect_draft(
    draft_id: DraftIdParam, body: Partial[EffectDraftUpdate], ledfx: LedFxDep
) -> EffectDraft:
    """Change a draft, show it on another light, or only renew it (an empty object).

    The light shows a new definition from its next frame on, and what moves goes on
    moving. With virtual_id the draft goes to that light, also back to one that it
    lost, and with null to none. 422 for a definition that can't be drawn there or a
    shape that takes too long, 409 when the light can't show the draft.

    A request that is refused changes nothing, and doesn't renew the draft. Of two
    that are sent at once the later one counts, for each field that both have.
    """
    draft = ledfx.drafts.get_or_raise(draft_id)  # a 404 before a 422
    update = body.apply(EffectDraftUpdate.of(draft))
    changes: DraftChanges = {}
    if "definition" in body.data:
        changes["description"] = checked(update.definition, ledfx.effects)
    if "name" in body.data:
        changes["name"] = update.name
    if "duration_s" in body.data:
        changes["duration_s"] = update.duration_s
    if "sound" in body.data:
        changes["sound"] = update.sound
    if "virtual_id" in body.data:
        changes["virtual_id"] = update.virtual_id
    if "shape" in body.data:
        changes["shape"] = update.shape.as_shape() if update.shape else None
    return await _shown(await ledfx.drafts.change(draft_id, **changes), ledfx)


@router.delete("/effect-drafts/{draft_id}", status=204)
async def delete_effect_draft(draft_id: DraftIdParam, ledfx: LedFxDep) -> None:
    """End a draft. Its light shows its own effect again."""
    ledfx.drafts.end(draft_id)


@router.post("/effect-drafts/{draft_id}/save")
async def save_effect_draft(
    draft_id: DraftIdParam, body: EffectDraftSave, ledfx: LedFxDep
) -> ChangedEffect | UnavailableEffect:
    """Save a draft as a new effect, or in place of a saved one, and end it.

    Its light runs the saved effect from now on, and what moves goes on moving. The
    answer is that of PUT /effects/{effect_id}. When it is refused, the
    draft goes on.
    """
    change = ledfx.drafts.save(draft_id, name=body.name, effect_id=body.effect_id)
    return shown_change(change, await ledfx.pictures.missing(change.entry.pictures))
