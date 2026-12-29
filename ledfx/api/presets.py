import logging
from collections.abc import Iterable
from json import JSONDecodeError
from typing import TYPE_CHECKING

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.v1_blender import settings_in_v1
from ledfx.configuration.presets import RESET_PRESET_ID, PresetCategory
from ledfx.old_effect_types import current_effect_type
from ledfx.preset_manager import ListedPreset
from ledfx.presets import ledfx_presets

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


def v1_category(preset: ListedPreset) -> PresetCategory:
    """The category v1 shows a preset in."""
    return "ledfx_presets" if preset.builtin else "user_presets"


def v1_presets(
    ledfx: "LedFxCore", effect_type: str, presets: Iterable[ListedPreset]
) -> dict[PresetCategory, dict[str, dict[str, object]]]:
    """Presets of an effect type as v1 shows them: by category, then by id,
    with the value of each saved color and gradient."""
    shown: dict[PresetCategory, dict[str, dict[str, object]]] = {
        "ledfx_presets": {},
        "user_presets": {},
    }
    for preset in presets:
        config = settings_in_v1(
            effect_type,
            ledfx.palette.plain_settings(effect_type, preset.config),
            preset.parts,
        )
        # v1-compat: the order of the keys differs between the two.
        if preset.builtin:
            entry: dict[str, object] = {"config": config, "name": preset.name}
        else:
            entry = {"name": preset.name, "config": config}
        shown[v1_category(preset)][preset.id] = entry
    return shown


def v1_builtin_presets(ledfx: "LedFxCore") -> dict[str, dict[str, object]]:
    """Every built-in preset by effect type, as GET /api/config shows them:
    with every setting, and without "reset". An effect type that isn't
    registered has no defaults to add, so its presets are shown as stored."""
    registered = ledfx.effects.types()
    shown: dict[str, dict[str, object]] = {}
    for effect_type, stored in ledfx_presets.items():
        if effect_type not in registered:
            shown[effect_type] = dict(stored)
            continue
        built_in = [
            preset
            for preset in ledfx.presets.presets_of(effect_type)
            if preset.builtin and preset.id != RESET_PRESET_ID
        ]
        shown[effect_type] = dict(
            v1_presets(ledfx, effect_type, built_in)["ledfx_presets"]
        )
    return shown


class PresetsEndpoint(RestEndpoint):
    """REST end-point for querying and managing presets"""

    ENDPOINT_PATH = "/api/effects/{effect_id}/presets"

    async def invalid_effect_id(self, effect_id: str) -> web.Response:
        """
        Helper function to handle the case when an invalid effect ID is provided.

        Args:
            effect_id (str): The ID of the effect that does not exist.

        Returns:
            Response: The invalid request response indicating the error message.

        """
        error_message = f"Effect {effect_id} does not exist"
        _LOGGER.warning("%s", error_message)
        return await self.invalid_request(error_message)

    async def get(self, effect_id: str) -> web.Response:
        """Get all presets for an effect

        Args:
            effect_id (str): The ID of the effect.

        Returns:
            web.Response: The HTTP response containing the presets for the effect.
        """
        effect_id = current_effect_type(effect_id)

        try:
            self._ledfx.effects.get_class(effect_id)
        except KeyError:
            return await self.invalid_effect_id(effect_id)

        response = {
            "status": "success",
            "effect": effect_id,
            **v1_presets(
                self._ledfx, effect_id, self._ledfx.presets.presets_of(effect_id)
            ),
        }
        return await self.bare_request_success(response)

    async def put(self, effect_id: str, request: web.Request) -> web.Response:
        """Rename a preset

        Args:
            effect_id (str): The ID of the effect.
            request (web.Request): The request containing `preset_id`, `category`, and `name`.

        Returns:
            web.Response: The HTTP response object.
        """
        effect_id = current_effect_type(effect_id)
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        preset_id = data.get("preset_id")
        category = data.get("category")
        name = data.get("name")

        if category is None:
            return await self.invalid_request(
                'Required attribute "category" was not provided'
            )
        if preset_id is None:
            return await self.invalid_request(
                'Required attribute "preset_id" was not provided'
            )

        if name is None:
            return await self.invalid_request(
                'Required attribute "name" was not provided'
            )
        if not isinstance(preset_id, str) or not isinstance(name, str):
            return await self.invalid_request('"preset_id" and "name" must be strings')

        if category not in ["ledfx_presets", "user_presets"]:
            return await self.invalid_request(
                f'Category {category} is not "ledfx_presets" or "user_presets"'
            )
        if category == "ledfx_presets":
            return await self.invalid_request("Built-in LedFx presets are read-only")

        try:
            self._ledfx.effects.get_class(effect_id)
        except KeyError:
            return await self.invalid_effect_id(effect_id)

        presets = self._ledfx.config.user_presets
        if preset_id not in presets.get(effect_id, {}):
            return await self.invalid_request(
                f"Preset {preset_id} does not exist for effect {effect_id} in category {category}"
            )

        self._ledfx.presets.update(effect_id, preset_id, name=name)
        return await self.request_success()

    async def delete(self, effect_id: str, request: web.Request) -> web.Response:
        """Delete a preset.

        Args:
            effect_id (str): The ID of the effect.
            request (web.Request): The request containing `preset_id` and `category`.

        Returns:
            web.Response: The HTTP response object.
        """
        effect_id = current_effect_type(effect_id)
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        preset_id = data.get("preset_id")
        category = data.get("category")

        if category is None:
            return await self.invalid_request(
                'Required attribute "category" was not provided'
            )

        if category not in ["ledfx_presets", "user_presets"]:
            return await self.invalid_request(
                f'Category {category} is not "ledfx_presets" or "user_presets"'
            )
        if category == "ledfx_presets":
            return await self.invalid_request("Built-in LedFx presets are read-only")

        try:
            self._ledfx.effects.get_class(effect_id)
        except KeyError:
            return await self.invalid_effect_id(effect_id)

        presets = self._ledfx.config.user_presets
        if effect_id not in presets:
            return await self.invalid_request(
                f"Effect {effect_id} does not exist in category {category}"
            )

        if not isinstance(preset_id, str):
            return await self.invalid_request(
                'Required attribute "preset_id" was not provided'
            )

        if preset_id not in presets[effect_id]:
            return await self.invalid_request(
                f"Preset {preset_id} does not exist for effect {effect_id} in category {category}"
            )

        self._ledfx.presets.delete(effect_id, preset_id)
        return await self.request_success()
