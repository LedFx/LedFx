import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import NotFound, ensure_writable
from ledfx.events import Event
from ledfx.integrations.qlc import (
    QLC,
    with_effect_name,
    with_effect_type,
    with_id_of_named_scene,
)

_LOGGER = logging.getLogger(__name__)


class QLCEndpoint(RestEndpoint):
    """REST end-point for querying and managing a QLC integration"""

    ENDPOINT_PATH = "/api/integrations/qlc/{integration_id}"

    async def _no_such_qlc(self, integration_id: str) -> web.Response:
        return await self.invalid_request(
            f"{integration_id} was not found or was not type qlc"
        )

    async def get(self, integration_id) -> web.Response:
        """
        Get info from QLC+ integration.

        Args:
            integration_id (str): The ID of the QLC+ integration.

        Returns:
            web.Response: The response containing the QLC+ integration information.
        """
        if integration_id is None:
            return await self.invalid_request(
                'Required attribute "integration_id" was not provided'
            )
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, QLC)
        except NotFound:
            return await self._no_such_qlc(integration_id)

        response = {}

        # generate dict of {effect_id: effect_name}
        effect_names = []
        for effect in self._ledfx.effects.classes().values():
            effect_names.append(effect.NAME)

        scene_ids = []
        for scene in self._ledfx.config.scenes.values():
            scene_ids.append(scene.name)

        response["event_types"] = {
            Event.EFFECT_SET: {
                "event_name": "Effect Set",
                "event_filters": {"effect_name": effect_names},
            },
            Event.EFFECT_CLEARED: {
                "event_name": "Effect Cleared",
                "event_filters": {},
            },
            Event.SCENE_ACTIVATED: {
                "event_name": "Scene Set",
                "event_filters": {"scene_id": scene_ids},
            },
        }

        response["qlc_widgets"] = await integration.get_widgets()

        response["qlc_listeners"] = integration.data
        return await self.bare_request_success(response)

    async def put(self, integration_id, request) -> web.Response:
        """Toggle a QLC event listener

        Args:
            integration_id (str): The ID of the integration.
            request (web.Request): The request object containing `event_type` and `event_filter`.

        Returns:
            web.Response: The response object.

        Raises:
            JSONDecodeError: If there is an error decoding the JSON data.
        """
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, QLC)
        except NotFound:
            return await self._no_such_qlc(integration_id)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        event_type = data.get("event_type")
        event_filter = data.get("event_filter")

        missing_attributes = []
        if event_type is None:
            missing_attributes.append("event_type")
        if event_filter is None:
            missing_attributes.append("event_filter")
        if missing_attributes:
            return await self.invalid_request(
                f"Required attributes {', '.join(missing_attributes)} were not provided"
            )

        if type(event_filter) is not dict:
            return await self.invalid_request(
                f'Invalid filter "{event_filter}", should be dictionary eg. {{ "scene_id" : "my scene" }} '
            )

        # Refused in safe mode before an unknown event is.
        ensure_writable(self._ledfx)
        # toggle the event listener
        event_filter = integration.filter_of_event(event_type, event_filter)
        event = integration.find_event(event_type, event_filter)
        if event is None:
            return await self.invalid_request(
                f"Could not find event with type {event_type} and filter {with_effect_name(event_filter)}"
            )
        integration.save_event(
            event_type, event_filter, active=not event.active, payload=event.payload
        )
        return await self.request_success()

    async def post(self, integration_id, request) -> web.Response:
        """
        Add a new QLC event listener or update an existing one.

        Args:
            integration_id (str): The ID of the integration.
            request (web.Request): The request object containing `event_type`, `event_filter` and `qlc_payload`.

        Returns:
            web.Response: The response object.
        """
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, QLC)
        except NotFound:
            return await self._no_such_qlc(integration_id)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        event_type = data.get("event_type")
        event_filter = data.get("event_filter")
        qlc_payload = data.get("qlc_payload")
        missing_attributes = []
        if event_type is None:
            missing_attributes.append("event_type")
        if event_filter is None:
            missing_attributes.append("event_filter")
        if qlc_payload is None:
            missing_attributes.append("qlc_payload")
        if missing_attributes:
            return await self.invalid_request(
                f"Required attributes {', '.join(missing_attributes)} were not provided"
            )

        if type(event_filter) is not dict:
            return await self.invalid_request(
                f'Invalid filter "{event_filter}", should be dictionary eg. {{ "scene_id" : "my scene" }} '
            )

        if type(qlc_payload) is not dict:
            return await self.invalid_request(
                f'Invalid payload "{qlc_payload}", should be dictionary eg. {{ "1" : 255 }} '
            )

        # Create a link between ledfx event and sending the payload
        event_filter = with_id_of_named_scene(event_filter, self._ledfx.scenes)
        if integration.find_event(event_type, event_filter) is None:
            event_filter = with_effect_type(event_filter)
        integration.save_event(
            event_type, event_filter, active=True, payload=qlc_payload
        )
        return await self.request_success()

    async def delete(self, integration_id, request) -> web.Response:
        """
        Delete a QLC event listener.

        Args:
            integration_id (str): The ID of the integration.
            request (web.Request): The request object containing `event_type` and `event_filter`.

        Returns:
            web.Response: The response object.
        """
        try:
            integration = self._ledfx.integrations.get_of_type(integration_id, QLC)
        except NotFound:
            return await self._no_such_qlc(integration_id)

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        event_type = data.get("event_type")
        event_filter = data.get("event_filter")
        missing_attributes = []
        if event_type is None:
            missing_attributes.append("event_type")
        if event_filter is None:
            missing_attributes.append("event_filter")
        if missing_attributes:
            return await self.invalid_request(
                f"Required attributes {', '.join(missing_attributes)} were not provided"
            )

        if type(event_filter) is not dict:
            return await self.invalid_request(
                f'Invalid filter "{event_filter}", should be dictionary eg. {{ "scene_id" : "my scene" }} '
            )
        # check that the event to delete exists
        event_filter = integration.filter_of_event(event_type, event_filter)
        if integration.find_event(event_type, event_filter) is None:
            return await self.invalid_request(
                f"Could not find event with type {event_type} and filter {with_effect_name(event_filter)}"
            )
        # Delete the listener and event from data
        integration.remove_event(event_type, event_filter)
        return await self.request_success()
