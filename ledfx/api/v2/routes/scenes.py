"""v2 scenes: list, create, read, change, delete, activate and deactivate."""

import asyncio
from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.core.turns import in_turns
from ledfx.api.v2.models.ids import SceneIdParam
from ledfx.api.v2.models.removal import SceneRemoval
from ledfx.api.v2.models.scenes import (
    Scene,
    SceneActivation,
    SceneCreate,
    SceneSnapshot,
    SceneUpdate,
    SceneUpdateView,
    stored_entries,
    stored_tags,
)
from ledfx.api.v2.models.virtuals import SwitchedOff, VirtualNotSet
from ledfx.configuration.models import Scene as StoredScene
from ledfx.configuration.models import replace_model
from ledfx.errors import NotFound, ensure_writable
from ledfx.events import Resource
from ledfx.images import image_of, picture_of

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="scenes")


def _shown(scene_id: str, ledfx: "LedFxCore") -> Scene:
    ledfx.derived_changes.look_at(Resource.SCENE)  # it shows active
    return Scene.of(
        scene_id,
        ledfx.scenes.get_or_raise(scene_id),
        ledfx,
        active=ledfx.scenes.is_active(scene_id),
    )


@router.get("/scenes")
async def list_scenes(ledfx: LedFxDep) -> list[Scene]:
    """List the scenes."""
    # The loop runs on between these steps, as many scenes are much work. Most of
    # it comes first and is remembered. The answer itself is of one moment, and
    # what changed meanwhile is worked out again for it.
    async for scene_id in in_turns(ledfx.scenes.ids()):
        if (scene := ledfx.scenes.get(scene_id)) is not None:
            Scene.of(scene_id, scene, ledfx, active=False)
    await asyncio.sleep(0)
    ledfx.derived_changes.look_at(Resource.SCENE)  # they show active
    active_ids = ledfx.scenes.active_ids()
    shown = [
        Scene.of(
            scene_id,
            ledfx.scenes.get_or_raise(scene_id),
            ledfx,
            active=scene_id in active_ids,
        )
        for scene_id in ledfx.scenes.ids()
    ]
    await asyncio.sleep(0)  # the answer is encoded next
    return shown


@router.post("/scenes", status=201, errors=[NotFound])
async def create_scene(body: SceneCreate, ledfx: LedFxDep) -> Scene:
    """Create a scene, by default from what the virtuals run now.

    A virtual that runs nothing gets the action stop, and a temporary effect
    counts as what it replaced. An unknown id in virtual_ids is a 404, and one in
    virtuals a 422. A name another scene has,
    ignoring case and surrounding spaces, is a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    if body.virtuals is not None:
        virtuals = stored_entries(body.virtuals, {}, ledfx)
    else:
        virtuals = ledfx.scenes.current_look(body.virtual_ids)
    scene_id = ledfx.scenes.create(
        StoredScene(
            name=body.name,
            scene_image=image_of(body.image),
            scene_tags=stored_tags(body.tags),
            virtuals=virtuals,
        )
    )
    return _shown(scene_id, ledfx)


@router.get("/scenes/{scene_id}")
async def get_scene(scene_id: SceneIdParam, ledfx: LedFxDep) -> Scene:
    """Get a scene."""
    return _shown(scene_id, ledfx)


@router.patch("/scenes/{scene_id}")
async def update_scene(
    scene_id: SceneIdParam, body: Partial[SceneUpdate], ledfx: LedFxDep
) -> Scene:
    """Change a scene's name, image, tags or virtuals.

    Only the fields sent change; virtuals replaces the whole list. An entry sent
    back as it was read is kept as it is, also when its virtual, effect type or
    preset is gone. Any other must name a virtual, effect type and preset there
    is; if it has both a preset and other settings than the preset's, that is a
    422, as the preset would win. All or nothing: a 4xx means nothing changed.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    scene = ledfx.scenes.get_or_raise(scene_id)
    update = body.apply(
        SceneUpdateView.of(_shown(scene_id, ledfx)), view=SceneUpdateView
    )
    virtuals = scene.virtuals
    if ("virtuals",) in body.changed:
        virtuals = stored_entries(update.virtuals, scene.virtuals, ledfx)
    changed = replace_model(
        scene,
        name=update.name,
        scene_image=(
            scene.scene_image  # an icon stays when null is sent back
            if update.image == picture_of(scene.scene_image)
            else image_of(update.image)
        ),
        scene_tags=(
            stored_tags(update.tags) if ("tags",) in body.changed else scene.scene_tags
        ),
        virtuals=virtuals,
    )
    ledfx.scenes.replace(scene_id, changed)
    return _shown(scene_id, ledfx)


@router.delete("/scenes/{scene_id}", status=204)
async def delete_scene(scene_id: SceneIdParam, ledfx: LedFxDep) -> None:
    """Delete a scene, and what refers to it.

    Playlists lose it (one left with no scene is deleted), and so do the startup
    and silence scenes and the integrations' triggers; see GET
    /scenes/{scene_id}/removal.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404
    ledfx.scenes.get_or_raise(scene_id)
    await ledfx.scenes.destroy(scene_id)


@router.get("/scenes/{scene_id}/removal")
async def get_scene_removal(scene_id: SceneIdParam, ledfx: LedFxDep) -> SceneRemoval:
    """Get what deleting the scene would take with it, and what it would change.

    It changes nothing, and is worked out as the delete itself does. The lights
    stay as they are.
    """
    return SceneRemoval.of(ledfx.scenes.plan_removal(scene_id))


@router.post("/scenes/{scene_id}/snapshot")
async def snapshot_scene(
    scene_id: SceneIdParam, body: SceneSnapshot, ledfx: LedFxDep
) -> Scene:
    """Give a scene what its virtuals run now.

    A virtual that runs nothing gets the action stop, and a temporary effect
    counts as what it replaced. Without virtual_ids, a virtual that the scene
    ignores stays ignored. With virtual_ids the scene has those virtuals
    afterwards, and no others. With name it is renamed in the same step; a name
    another scene has, ignoring case and surrounding spaces, is a 409. All or
    nothing: a 4xx means nothing changed.
    """
    ledfx.scenes.take_snapshot(scene_id, body.virtual_ids, name=body.name)
    return _shown(scene_id, ledfx)


@router.post("/scenes/{scene_id}/activate")
async def activate_scene(scene_id: SceneIdParam, ledfx: LedFxDep) -> SceneActivation:
    """Give the scene's virtuals what it has for them.

    Answers the virtuals it could not set, and why: one that is gone, say, or
    whose effect type is. The others are set. switched_off has the lights that
    LedFx switched off for them, but none that the scene stops itself.
    """
    with ledfx.virtuals.noting_switched_off() as switched_off:
        not_set = ledfx.scenes.start(scene_id)
    return SceneActivation(
        not_set=VirtualNotSet.each(not_set),
        switched_off=SwitchedOff.each(switched_off),
    )


@router.post("/scenes/{scene_id}/deactivate", status=204)
async def deactivate_scene(scene_id: SceneIdParam, ledfx: LedFxDep) -> None:
    """Clear the effects of the virtuals that the scene sets.

    A virtual whose action is ignore keeps its effect.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404
    ledfx.scenes.get_or_raise(scene_id)
    ledfx.scenes.deactivate(scene_id)
