# from ledfx.events import Event
import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.integrations.spotify import Spotify

_LOGGER = logging.getLogger(__name__)


class QLCEndpoint(RestEndpoint):
    """REST end-point for querying and managing a Spotify integration"""

    ENDPOINT_PATH = "/api/integrations/spotify/{integration_id}"

    async def _no_such_spotify(self, integration_id: str) -> web.Response:
        return await self.invalid_request(
            f"{integration_id} was not found or was not type spotify"
        )

    async def _trigger_fields(
        self, data: dict[str, object]
    ) -> tuple[object, ...] | web.Response:
        """(scene_id, song_id, song_name, song_position) from a request body,
        or the failure response if one is missing."""
        fields = ("scene_id", "song_id", "song_name", "song_position")
        missing = [field for field in fields if data.get(field) is None]
        if missing:
            return await self.invalid_request(
                f"Required attributes {', '.join(missing)} were not provided"
            )
        return tuple(data[field] for field in fields)

    async def get(self, integration_id) -> web.Response:
        """
        Get all song triggers

        Args:
            integration_id (str): The ID of the integration

        Returns:
            web.Response: The response containing the song triggers

        """
        if integration_id is None:
            return await self.invalid_request(
                'Required attribute "integration_id" was not provided'
            )
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, Spotify)
        except NotFound:
            return await self._no_such_spotify(integration_id)

        response = integration.get_triggers()
        return await self.bare_request_success(response)

    async def put(self, integration_id, request) -> web.Response:
        """
        Move a Spotify song trigger to another scene

        The trigger is the one create_trigger made for this `song_id` and
        `song_position`; it is reassigned to `scene_id` (and `song_name`
        updated). This is what the frontend's edit-trigger sends.

        Args:
            integration_id (str): The ID of the Spotify integration
            request (web.Request): The request object containing `scene_id`, `song_id`, `song_name`, and `song_position`.

        Returns:
            web.Response: The response object

        """
        if integration_id is None:
            return await self.invalid_request(
                'Required attribute "integration_id" was not provided'
            )
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, Spotify)
        except NotFound:
            return await self._no_such_spotify(integration_id)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        trigger = await self._trigger_fields(data)
        if isinstance(trigger, web.Response):
            return trigger

        try:
            integration.move_trigger(*trigger)
        except NotFound as err:  # the scene or the trigger
            return await self.invalid_request(f"{err.kind} {err.id} does not exist")
        return await self.request_success()

    async def post(self, integration_id, request) -> web.Response:
        """
        Add Spotify song trigger

        Args:
            integration_id (str): The ID of the Spotify integration.
            request (web.Request): The HTTP request object containing `scene_id`, `song_id`, `song_name`, and `song_position`.

        Returns:
            web.Response: The HTTP response object.
        """
        if integration_id is None:
            return await self.invalid_request(
                'Required attribute "integration_id" was not provided'
            )
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, Spotify)
        except NotFound:
            return await self._no_such_spotify(integration_id)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        trigger = await self._trigger_fields(data)
        if isinstance(trigger, web.Response):
            return trigger

        try:
            integration.create_trigger(*trigger)
        except NotFound as err:
            return await self.invalid_request(f"{err.kind} {err.id} does not exist")
        except Conflict as err:
            return await self.invalid_request(f"{err.detail}; use PUT to move it")
        return await self.request_success()

    async def delete(self, integration_id, request) -> web.Response:
        """Delete a Spotify song trigger

        Args:
            integration_id (str): The ID of the integration.
            request (web.Request): The request object containing `trigger_id`.

        Returns:
            web.Response: The response object.
        """
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, Spotify)
        except NotFound:
            return await self._no_such_spotify(integration_id)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        trigger_id = data.get("trigger_id")

        if trigger_id is None:
            return await self.invalid_request(
                'Required attribute "trigger_id" was not provided'
            )

        # Refused in safe mode, also for an unknown trigger.
        ensure_writable(self._ledfx)
        try:
            integration.remove_trigger(trigger_id)
        except NotFound:
            pass  # v1 has always called this a success
        return await self.request_success()
