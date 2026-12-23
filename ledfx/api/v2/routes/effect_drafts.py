"""Effects that are being made: shown on a light, and changed while they run."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.effect_definitions import (
    ChangedEffectDefinition,
    UnavailableEffectDefinition,
    shown_change,
)
from ledfx.api.v2.models.effect_drafts import (
    EffectDraft,
    EffectDraftChange,
    EffectDraftCreate,
    EffectDraftOutput,
    EffectDraftSave,
)
from ledfx.api.v2.models.ids import DraftIdParam
from ledfx.api.v2.routes.effect_definitions import checked
from ledfx.drafts import Draft
from ledfx.effect_builder.program import picture_srcs
from ledfx.errors import NotFound

router = Router(tag="effects")


async def _shown(draft: Draft, ledfx: LedFxDep) -> EffectDraft:
    missing = await ledfx.pictures.missing(picture_srcs(draft.description))
    return EffectDraft.of(draft, missing)


@router.get("/effect-drafts")
async def list_effect_drafts(ledfx: LedFxDep) -> list[EffectDraft]:
    """List the effects that are being made."""
    drafts = ledfx.drafts.all()
    used = {src for draft in drafts for src in picture_srcs(draft.description)}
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

    A draft ends duration_s seconds after the last PUT that was accepted. There can
    be 8.

    404 for an unknown light or saved effect. 409 for a light that is streamed to or
    has no pixels. 422 as when saving a
    definition, and when the light can't draw it in time.
    """
    draft = await ledfx.drafts.create(
        checked(body.definition),
        duration_s=body.duration_s,
        name=body.name,
        effect_id=body.effect_id,
        virtual_id=body.virtual_id,
        shape=body.shape.as_shape() if body.shape else None,
        sound=body.sound,
    )
    return await _shown(draft, ledfx)


@router.get("/effect-drafts/{draft_id}")
async def get_effect_draft(draft_id: DraftIdParam, ledfx: LedFxDep) -> EffectDraft:
    """Get a draft, and how it runs."""
    return await _shown(ledfx.drafts.get_or_raise(draft_id), ledfx)


@router.put("/effect-drafts/{draft_id}")
async def change_effect_draft(
    draft_id: DraftIdParam, body: EffectDraftChange, ledfx: LedFxDep
) -> EffectDraft:
    """Change a draft, or only renew it (an empty object).

    The light shows a new definition from its next frame on, and what moves goes on
    moving. A definition that can't be drawn, or a shape that takes too long, is refused
    (422), and nothing changes. Of two requests that are sent at once the later one
    counts, for each field that both have.
    """
    ledfx.drafts.get_or_raise(draft_id)  # a 404 before a 422
    description = None if body.definition is None else checked(body.definition)
    draft = await ledfx.drafts.change(
        draft_id,
        description=description,
        duration_s=body.duration_s,
        name=body.name,
        sound=body.sound,
        shape=body.shape.as_shape() if body.shape else None,
    )
    return await _shown(draft, ledfx)


@router.delete("/effect-drafts/{draft_id}", status=204)
async def delete_effect_draft(draft_id: DraftIdParam, ledfx: LedFxDep) -> None:
    """End a draft. Its light shows its own effect again."""
    ledfx.drafts.end(draft_id)


@router.put("/effect-drafts/{draft_id}/output")
async def move_effect_draft(
    draft_id: DraftIdParam, body: EffectDraftOutput, ledfx: LedFxDep
) -> EffectDraft:
    """Show a draft on another light, on none, or again on one that it lost.

    This renews it too. 409 when the light can't show it, and the draft stays where
    it is. Of two that are sent at once the later one counts.
    """
    return await _shown(await ledfx.drafts.move(draft_id, body.virtual_id), ledfx)


@router.post("/effect-drafts/{draft_id}/save")
async def save_effect_draft(
    draft_id: DraftIdParam, body: EffectDraftSave, ledfx: LedFxDep
) -> ChangedEffectDefinition | UnavailableEffectDefinition:
    """Save a draft as a new effect, or in place of a saved one, and end it.

    Its light runs the saved effect from now on, and what moves goes on moving. The
    answer is that of PUT /effect-definitions/{effect_id}. When it is refused, the
    draft goes on.
    """
    change = ledfx.drafts.save(draft_id, name=body.name, effect_id=body.effect_id)
    return shown_change(change, await ledfx.pictures.missing(change.entry.pictures))
