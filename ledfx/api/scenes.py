import logging
from json import JSONDecodeError
from typing import TYPE_CHECKING

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.api.presets import v1_category
from ledfx.api.v1_blender import settings_in_v1, taken_from_v1
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Scene, SceneVirtual
from ledfx.old_effect_types import current_effect_type

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Longest delay, in seconds, a PUT activate_in may schedule (24 hours).
MAX_SCENE_DELAY = 86400


def plain_scene(ledfx: "LedFxCore", scene: Scene) -> Scene:
    """scene as v1 shows it: with the value of each saved color and gradient, and
    settings in place of the parts of an effect, of which v1 knows nothing."""
    virtuals = {
        virtual_id: effect.model_copy(
            update={
                "config": settings_in_v1(
                    effect.type,
                    ledfx.palette.plain_settings(effect.type, effect.config or {}),
                    effect.parts,
                ),
                "parts": {},
            }
        )
        if effect.type is not None and (effect.config or effect.parts)
        else effect
        for virtual_id, effect in scene.virtuals.items()
    }
    return scene.model_copy(update={"virtuals": virtuals})


def scene_payload(
    ledfx: "LedFxCore", scene: Scene, *, active: bool
) -> dict[str, object]:
    """A scene as the API shows it: active state and matched presets added."""
    shown = plain_scene(ledfx, scene)
    payload = shown.model_dump()
    payload["active"] = active
    virtuals_with_presets = {}
    for virtual_id, effect_data in shown.virtuals.items():
        virtual_payload = effect_data.model_dump()
        stored = scene.virtuals[virtual_id]
        if stored.type is not None and (stored.config or stored.parts):
            preset = ledfx.presets.matching(
                stored.type, stored.config or {}, stored.parts
            )
            if preset is not None:
                virtual_payload["preset"] = preset.id
                virtual_payload["preset_category"] = v1_category(preset)
        virtuals_with_presets[virtual_id] = virtual_payload
    payload["virtuals"] = virtuals_with_presets
    return payload


class ScenesEndpoint(RestEndpoint):
    """REST end-point for querying and managing scenes"""

    ENDPOINT_PATH = "/api/scenes"

    async def get(self) -> web.Response:
        """
        Get all scenes with preset detection.

        Returns:
            web.Response: The response containing the scenes.
        """
        active_ids = self._ledfx.scenes.active_ids()
        scenes_with_state = {
            scene_id: scene_payload(
                self._ledfx,
                self._ledfx.scenes.get_or_raise(scene_id),
                active=scene_id in active_ids,
            )
            for scene_id in self._ledfx.scenes.ids()
        }

        response = {
            "status": "success",
            "scenes": scenes_with_state,
        }
        return await self.bare_request_success(response)

    async def delete(self, request: web.Request) -> web.Response:
        """Delete a scene"""
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        scene_id = data.get("id")
        if not isinstance(scene_id, str):
            return await self.invalid_request(
                'Required attribute "id" was not provided'
            )

        if self._ledfx.scenes.get(scene_id) is None:
            error_message = f"Scene {scene_id} does not exist"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message)

        await self._ledfx.scenes.destroy(scene_id)
        return await self.request_success()

    async def put(self, request: web.Request) -> web.Response:
        """Activate a scene

        Args:
            request (web.Request): The request containing the scene `id` and `action`.

        Returns:
            web.Response: The HTTP response object.

        """

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        action = data.get("action")
        if action is None:
            return await self.invalid_request(
                'Required attribute "action" was not provided'
            )

        if action not in ["activate", "activate_in", "deactivate", "rename"]:
            return await self.invalid_request(f'Invalid action "{action}"')

        sent_id = data.get("id")
        if not isinstance(sent_id, str):
            return await self.invalid_request(
                'Required attribute "id" was not provided'
            )

        scene_id = self._ledfx.scenes.id_of_typed(sent_id)
        if scene_id is None:
            return await self.invalid_request(f"Scene {sent_id} does not exist")
        scene = self._ledfx.scenes.get_or_raise(scene_id)

        if action == "activate_in":
            ms = data.get("ms")
            if ms is None:
                return await self.invalid_request(
                    'Required attribute "ms" was not provided'
                )
            # Despite its name, "ms" has always been a delay in seconds.
            if (
                isinstance(ms, bool)
                or not isinstance(ms, int | float)
                or not 0 <= ms <= MAX_SCENE_DELAY
            ):
                return await self.invalid_request(
                    f'"ms" must be a number of seconds from 0 to {MAX_SCENE_DELAY}'
                )
            self._ledfx.scenes.activate_in(scene_id, ms)
            return await self.request_success(
                "info", f"Scene {scene.name} will activate in {ms}s"
            )

        if action == "activate":
            activated = self._ledfx.scenes.activate(scene_id)
            if not activated:
                return await self.invalid_request(
                    f"Scene {scene_id} could not be activated"
                )
            return await self.request_success("info", f"Activated {scene.name}")
        elif action == "deactivate":
            deactivated = self._ledfx.scenes.deactivate(scene_id)
            if not deactivated:
                return await self.invalid_request(
                    f"Scene {scene_id} could not be deactivated"
                )
            return await self.request_success("info", f"Deactivated {scene.name}")

        elif action == "rename":
            name = data.get("name")
            if name is None:
                return await self.invalid_request(
                    'Required attribute "name" was not provided'
                )

            old_name = scene.name
            try:
                self._ledfx.scenes.rename(scene_id, name)
            except ValidationError as err:
                return await self.validation_error(err)
            return await self.request_success("info", f"Renamed {old_name} to {name}")

    async def post(self, request: web.Request) -> web.Response:
        """
        Save current effects of virtuals as a scene.

        Args:
            request (web.Request): The request object containing `name`, `scene_tags`, `scene_puturl`, `scene_payload`, `scene_midiactivate` (optional), `scene_image` (optinal), and `virtuals` (optional).

        Returns:
            web.Response: The HTTP response object.
        """

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        scene_name = data.get("name")
        scene_tags = data.get("scene_tags")
        scene_puturl = data.get("scene_puturl")
        scene_payload = data.get("scene_payload")
        scene_midiactivate = data.get("scene_midiactivate")
        scene_image = data.get("scene_image")
        scene_snapshot = data.get("snapshot", False)
        scene_id = data.get("id")

        if scene_id is not None and not isinstance(scene_id, str):
            return await self.invalid_request('"id" must be a string')
        if scene_name is not None and not isinstance(scene_name, str):
            return await self.invalid_request('"name" must be a string')
        virtuals = data.get("virtuals")
        if virtuals is not None and not isinstance(virtuals, dict):
            return await self.invalid_request('"virtuals" must be an object')

        # Determine operation: update if ID provided, create if not
        if scene_id:
            # ID provided - must be an update
            if self._ledfx.scenes.get(scene_id) is None:
                error_message = f"Scene with id '{scene_id}' does not exist. To create a new scene, omit the 'id' field."
                _LOGGER.warning("%s", error_message)
                return await self.invalid_request(error_message)
            is_update = True
        else:
            # No ID - create operation, name is required
            if scene_name is None or scene_name == "":
                error_message = "Required attribute 'name' was not provided"
                _LOGGER.warning("%s", error_message)
                return await self.invalid_request(error_message)
            is_update = False

        if is_update:
            # Update existing scene - preserve existing config
            scene_config = self._ledfx.scenes.get(scene_id).model_dump()

            # Only update fields that were explicitly provided
            if scene_name is not None:
                scene_config["name"] = scene_name
            if scene_tags is not None:
                scene_config["scene_tags"] = scene_tags
            if scene_puturl is not None:
                scene_config["scene_puturl"] = scene_puturl
            if scene_payload is not None:
                scene_config["scene_payload"] = scene_payload
            if scene_midiactivate is not None:
                scene_config["scene_midiactivate"] = scene_midiactivate
            if scene_image is not None:
                scene_config["scene_image"] = scene_image
        else:
            # Create new scene - SceneManager.create gives it a new id
            if scene_image is None:
                scene_image = "Wallpaper"

            if virtuals is None:
                scene_snapshot = True

            scene_config = {
                "name": scene_name,
                "virtuals": {},
                "scene_image": scene_image,
                "scene_puturl": scene_puturl,
                "scene_tags": scene_tags,
                "scene_payload": scene_payload,
                "scene_midiactivate": scene_midiactivate,
            }

        # handle virtuals
        # if not a snapshot replace with provided, or keep existing
        # if a snapshot grab current
        if not scene_snapshot:
            if virtuals is None:
                # preserve existing virtuals if none provided
                pass
            else:
                scene_virtuals: dict[str, object] = {}
                scene_config["virtuals"] = scene_virtuals
                for virtualid in virtuals:
                    virtual_data = virtuals[virtualid]
                    if not isinstance(virtual_data, dict):
                        continue

                    # Preserve the entire virtual config including action field
                    virtual_config = {}

                    # Copy action field if present
                    if "action" in virtual_data:
                        virtual_config["action"] = virtual_data["action"]

                    # Copy type and config if present (for activate action or legacy)
                    if "type" in virtual_data:
                        virtual_config["type"] = current_effect_type(
                            virtual_data["type"]
                        )
                    if "config" in virtual_data:
                        virtual_config |= self._with_what_v1_lacks(
                            scene_id, virtualid, virtual_data
                        )

                    # Copy preset if present (for activate action with preset)
                    # Only save preset if type is also present (preset requires type)
                    if "preset" in virtual_data:
                        if "type" in virtual_data:
                            virtual_config["preset"] = virtual_data["preset"]
                        else:
                            _LOGGER.warning(
                                "Virtual '%s' has 'preset' field but missing required 'type' field. "
                                "Preset field will not be saved.",
                                virtualid,
                            )

                    scene_virtuals[virtualid] = virtual_config
        else:
            # Force a snapshot of current virtual effects
            scene_config["virtuals"] = self._ledfx.scenes.snapshot_virtuals()

        try:
            scene = Scene.model_validate(scene_config)
        except ValidationError as err:
            return await self.validation_error(err)
        if is_update:
            self._ledfx.scenes.replace(scene_id, scene)
        else:
            scene_id = self._ledfx.scenes.create(scene)

        response = {
            "status": "success",
            "scene": {"id": scene_id, "config": plain_scene(self._ledfx, scene)},
        }
        return await self.bare_request_success(response)

    def _with_what_v1_lacks(
        self, scene_id: str | None, virtual_id: str, sent: dict[str, object]
    ) -> dict[str, object]:
        """The config a client sent for a virtual, with what v1 doesn't show of the
        effect that it had before: before in this scene, or for a new entry in the
        effect that runs. A setting that has the value of the saved color or gradient
        from there stays linked to that, and the parts of the effect stay but for those
        that the client changed."""
        config = sent["config"]
        if not isinstance(config, dict):
            return {"config": config}
        scene = self._ledfx.scenes.get(scene_id) if scene_id else None
        before = scene.virtuals.get(virtual_id) if scene is not None else None
        virtual = self._ledfx.virtuals.get(virtual_id)
        if before is None and virtual is not None and virtual.running_effect:
            running = virtual.running_effect.to_store()
            before = SceneVirtual.model_validate(running.model_dump())
        effect_type = current_effect_type(sent.get("type"))
        if not isinstance(effect_type, str):
            return {"config": config}
        if before is None or before.type != effect_type:
            before = SceneVirtual()
        parts_before = before.parts
        if not parts_before:  # then the scene started those of its preset
            parts_before = self._ledfx.scenes.parts_started_by(
                VirtualId(virtual_id), before
            )
        settings, parts = taken_from_v1(effect_type, config, parts_before)
        settings = self._ledfx.palette.with_ids_kept(before.config or {}, settings)
        return {"config": settings, "parts": parts}
