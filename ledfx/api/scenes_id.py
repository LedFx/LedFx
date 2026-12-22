import logging

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.scenes import scene_payload

_LOGGER = logging.getLogger(__name__)


class SceneEndpoint(RestEndpoint):
    """REST end-point for querying and deleting a single scene"""

    ENDPOINT_PATH = "/api/scenes/{scene_id}"

    async def get(self, scene_id: str) -> web.Response:
        """
        Get a single scene by ID.

        Args:
            scene_id (str): The scene ID from the URL path.

        Returns:
            web.Response: The response containing the scene.
        """
        scene = self._ledfx.scenes.get(scene_id)
        if scene is None:
            return await self.invalid_request(f"Scene {scene_id} does not exist")

        payload = scene_payload(
            self._ledfx, scene, active=self._ledfx.scenes.is_active(scene_id)
        )

        response = {
            "status": "success",
            "scene": {
                "id": scene_id,
                "config": payload,
            },
        }
        return await self.bare_request_success(response)

    async def delete(self, scene_id: str) -> web.Response:
        """
        Delete a scene by ID (RESTful endpoint).

        Args:
            scene_id (str): The scene ID from the URL path.

        Returns:
            web.Response: The response indicating success or failure.
        """
        if self._ledfx.scenes.get(scene_id) is None:
            return await self.invalid_request("Scene not found")

        await self._ledfx.scenes.destroy(scene_id)
        return await self.request_success(
            type="success", message=f"Scene '{scene_id}' deleted."
        )
