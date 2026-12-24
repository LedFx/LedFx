import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.names import name_and_id

_LOGGER = logging.getLogger(__name__)

# An update that leaves one of these out keeps its value: a client that does not
# know them would switch TLS off. Every other setting goes back to its default.
KEPT_WHEN_LEFT_OUT = ("tls", "ca_certificate")


class IntegrationsEndpoint(RestEndpoint):
    """REST end-point for querying and managing integrations"""

    ENDPOINT_PATH = "/api/integrations"

    async def get(self, request=None) -> web.Response:
        """
        Get info of all integrations.

        Returns:
            web.Response: The response containing the info of all integrations. Optionally filtered by info attribute passed in the request body.
        """
        response = {"status": "success", "integrations": {}}
        for integration in self._ledfx.integrations.values():
            response["integrations"][integration.id] = {
                "id": integration.id,
                "type": integration.type,
                "active": integration.active,
                "status": integration.status_in_v1,
                "beta": integration.beta,
                "data": integration.data,
                "config": integration.config,
            }

        if request.body_exists:
            try:
                data = await request.json()
            except JSONDecodeError:
                return await self.json_decode_error()
            if not isinstance(data, dict):
                return await self.invalid_request("Request body must be a JSON object")
            info = data.get("info")
            for integration in self._ledfx.integrations.values():
                if info not in response["integrations"][integration.id]:
                    return await self.invalid_request(
                        f"info attribute {info} not found"
                    )
                response["integrations"][integration.id] = {
                    info: response["integrations"][integration.id][info]
                }
        return await self.bare_request_success(response)

    async def put(self, request: web.Request) -> web.Response:
        """Toggle an integration on or off.

        Args:
            request (web.Request): The request object with the integration `id` to toggle.

        Returns:
            A web.Response object.
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        integration_id = data.get("id")
        if not isinstance(integration_id, str):
            return await self.invalid_request(
                "Required attribute 'id' was not provided"
            )

        integration = self._ledfx.integrations.get(integration_id)

        if integration is None:
            return await self.invalid_request(
                f"Integration with id {integration_id} not found"
            )

        await self._ledfx.integrations.set_active(
            integration_id, not integration.active
        )
        return await self.request_success()

    async def delete(self, request: web.Request) -> web.Response:
        """
        Delete an integration, erasing all its configuration
        NOTE: THIS DOES NOT TURN OFF THE INTEGRATION, IT DELETES IT!
        USE PUT TO TOGGLE!

        Args:
            request (web.Request): The request object containing the integration `id` to be deleted.

        Returns:
            A web.Response indicating the success or failure of the deletion.
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        integration_id = data.get("id")
        if not isinstance(integration_id, str):
            return await self.invalid_request(
                "Required attribute 'id' was not provided"
            )

        integration = self._ledfx.integrations.get(integration_id)
        if integration is None:
            return await self.invalid_request(
                f"Integration with id {integration_id} not found"
            )

        await self._ledfx.integrations.remove(integration_id)
        return await self.request_success()

    async def post(self, request: web.Request) -> web.Response:
        """Create a new integration, or update an existing one"""
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        sent_config = data.get("config")

        if sent_config is None:
            return await self.invalid_request(
                'Required attribute "config" was not provided'
            )

        integration_type = data.get("type")
        if not isinstance(integration_type, str):
            return await self.invalid_request(
                'Required attribute "type" was not provided'
            )
        # Validate before an update destroys the running integration.
        try:
            integration_class = self._ledfx.integrations.get_class(integration_type)
        except KeyError:
            return await self.invalid_request(
                f"Unknown integration type: {integration_type}"
            )
        try:
            integration_config = (
                integration_class.config_model().model_validate(sent_config).as_dict()
            )
        except ValidationError as err:
            return await self.validation_error(err)

        # Allow for id be None for new integrations
        integration_id = data.get("id")
        if integration_id is not None and not isinstance(integration_id, str):
            return await self.invalid_request("'id' must be a string")

        if integration_id is None:
            # Create new integration if no id is given
            _LOGGER.info(
                "Creating %s integration",
                integration_type,
            )
            self._ledfx.integrations.add(integration_type, integration_config)
            return await self.request_success()

        # Update existing integration if valid id is given
        existing_integration = self._ledfx.integrations.get(integration_id)
        if existing_integration is None:
            return await self.invalid_request(
                f"Integration with id {integration_id} not found"
            )
        if existing_integration.type != integration_type:
            return await self.invalid_request(
                f"Integration {integration_id} is a {existing_integration.type} "
                f"integration, not {integration_type}"
            )

        _LOGGER.info(
            "Updating %s integration %s",
            integration_type,
            name_and_id(existing_integration.name, integration_id),
        )
        for name in KEPT_WHEN_LEFT_OUT:
            if name in integration_config and name not in sent_config:
                integration_config[name] = getattr(existing_integration.config, name)
        await self._ledfx.integrations.update(integration_id, integration_config)
        return await self.request_success()
