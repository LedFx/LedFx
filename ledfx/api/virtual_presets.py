import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.presets import v1_category, v1_presets
from ledfx.api.v1_blender import config_in_v1
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Preset
from ledfx.configuration.presets import (
    PresetCategory,
    look_of_running,
    preset_category,
)
from ledfx.errors import Conflict, NotFound
from ledfx.old_effect_types import current_effect_type

_LOGGER = logging.getLogger(__name__)


def missing_preset_reason(
    user_presets: dict[str, dict[str, Preset]],
    category: PresetCategory,
    effect_id: str,
    preset_id: str,
) -> str:
    """v1-compat: why v1 refuses a preset it cannot find. It names the effect
    when the category holds no presets for it at all, else the preset."""
    if effect_id not in preset_category(user_presets, category):
        return f"Effect {effect_id} does not exist in category {category}"
    return (
        f"Preset {preset_id} does not exist for effect {effect_id} "
        f"in category {category}"
    )


class VirtualPresetsEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/virtuals/{virtual_id}/presets"

    async def get(self, virtual_id: str) -> web.Response:
        """
        Get presets for active effect of a virtual

        Parameters:
        - virtual_id: The ID of the virtual

        Returns:
        - web.Response: The response containing the presets for the active effect of the virtual
        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        effect_id, _ = self._ledfx.virtuals.running_effect(VirtualId(virtual_id))
        look = look_of_running(virtual.running_effect)
        presets = self._ledfx.presets.presets_of(effect_id)
        shown = v1_presets(self._ledfx, effect_id, presets)
        for preset in presets:
            shown[v1_category(preset)][preset.id]["active"] = (
                self._ledfx.presets.is_shown_by(preset, look)
            )

        response = {
            "status": "success",
            "virtual": virtual_id,
            "effect": effect_id,
            **shown,
        }
        return await self.bare_request_success(response)

    async def put(self, virtual_id: str, request: web.Request) -> web.Response:
        """Set active effect of virtual to a preset.

        Args:
            virtual_id (str): The ID of the virtual.
            request (web.Request): The request object containing `category`, `effect_id`, and `preset_id`.

        Returns:
            web.Response: The HTTP response object.

        Raises:
            JSONDecodeError: If there is an error decoding the JSON data.
        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        category = data.get("category")
        effect_id = current_effect_type(data.get("effect_id"))
        preset_id = data.get("preset_id")

        missing_attributes = []

        if category is None:
            missing_attributes.append("category")
        if preset_id is None:
            missing_attributes.append("preset_id")
        if effect_id is None:
            missing_attributes.append("effect_id")

        if missing_attributes:
            return await self.invalid_request(
                f"Required attributes {', '.join(missing_attributes)} were not provided"
            )
        if not all(isinstance(v, str) for v in (category, effect_id, preset_id)):
            return await self.invalid_request(
                "category, effect_id and preset_id must be strings"
            )
        if not self._ledfx.effects.knows(effect_id):
            return await self.invalid_request(f"Unknown effect type: {effect_id}")

        if category != "ledfx_presets" and category != "user_presets":
            return await self.invalid_request(
                f'Category {category} is not "ledfx_presets" or "user_presets"'
            )

        try:
            virtual = self._ledfx.presets.apply(
                VirtualId(virtual_id), effect_id, preset_id, category
            )
        except NotFound:  # the preset: the virtual was found above
            return await self.invalid_request(
                missing_preset_reason(
                    self._ledfx.config.user_presets, category, effect_id, preset_id
                )
            )
        except Conflict as err:
            # v1-compat: the refusal text v1 has always answered with.
            error_message = f"Unable to set effect on virtual {virtual_id}: {err}"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message)

        effect = virtual.active_effect
        effect_response = {}
        effect_response["config"] = config_in_v1(effect)
        effect_response["name"] = effect.name
        effect_response["type"] = effect.type

        response = {"status": "success", "effect": effect_response}
        return await self.bare_request_success(response)

    async def post(self, virtual_id: str, request: web.Request) -> web.Response:
        """
        Save configuration of active virtual effect as a user preset.

        Args:
            virtual_id (str): The ID of the virtual effect.
            request (web.Request): The request object containing the new preset `name`.

        Returns:
            web.Response: The HTTP response object.


        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        vid = VirtualId(virtual_id)
        self._ledfx.virtuals.running_effect(vid)  # refuses if there is none
        saved_config = config_in_v1(virtual.active_effect)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        preset_name = data.get("name")
        if preset_name is None:
            return await self.invalid_request(
                'Required attribute "name" was not provided'
            )
        preset_id = self._ledfx.presets.save_running_effect(vid, preset_name)

        response = {
            "status": "success",
            "preset": {
                "id": preset_id,
                "name": preset_name,
                "config": saved_config,
            },
        }
        return await self.bare_request_success(response)

    async def delete(self, virtual_id: str) -> web.Response:
        """Clear the effect of a virtual. It deletes no preset, and stays as it is
        for the programs that use it: DELETE /api/effects/{effect_id}/presets/{preset_id}
        deletes one.

        Args:
            virtual_id (str): The ID of the virtual whose effect to clear.

        Returns:
            web.Response: The response indicating the success.
        """
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request(f"Virtual with ID {virtual_id} not found")

        self._ledfx.virtuals.clear_effect(VirtualId(virtual_id))

        response = {"status": "success", "effect": {}}
        return await self.bare_request_success(response)
