import logging

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.old_effect_types import current_effect_type

_LOGGER = logging.getLogger(__name__)


class PresetDeleteEndpoint(RestEndpoint):
    """REST end-point for deleting user presets"""

    ENDPOINT_PATH = "/api/effects/{effect_id}/presets/{preset_id}"

    async def delete(self, effect_id: str, preset_id: str) -> web.Response:
        """Delete a user preset.

        Args:
            effect_id (str): The ID of the effect.
            preset_id (str): The ID of the preset to delete.

        Returns:
            web.Response: The HTTP response object.
        """
        effect_id = current_effect_type(effect_id)
        # Validate effect exists
        try:
            self._ledfx.effects.get_class(effect_id)
        except KeyError:
            error_message = f"Effect {effect_id} does not exist"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message)

        # Check if effect has any user presets
        user_presets = self._ledfx.config.user_presets
        if effect_id not in user_presets:
            return await self.invalid_request(f"Effect {effect_id} has no user presets")

        # Check if preset exists
        if preset_id not in user_presets[effect_id]:
            return await self.invalid_request(
                f"Preset {preset_id} does not exist for effect {effect_id} in user presets"
            )

        self._ledfx.presets.delete(effect_id, preset_id)
        return await self.request_success()
