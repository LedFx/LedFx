import contextlib
import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.devices import OddReply
from ledfx.errors import RefusedConfig

_LOGGER = logging.getLogger(__name__)


class DevicesEndpoint(RestEndpoint):
    """REST end-point for querying and managing devices"""

    ENDPOINT_PATH = "/api/devices"

    def _own_virtual_id(self, device_id: str) -> str | None:
        """The id of the device's own virtual, which may differ from the
        device's, or None when it has none."""
        own_virtual = self._ledfx.virtuals.own_virtual(device_id)
        return own_virtual.id if own_virtual is not None else None

    async def get(self) -> web.Response:
        """
        Retrieves information about all devices.

        Returns:
            web.Response: The response containing the device information.
        """
        response = {"status": "success", "devices": {}}
        for device in self._ledfx.devices.values():
            response["devices"][device.id] = {
                "config": device.config,
                "id": device.id,
                "type": device.type,
                "online": device.online,
                "virtuals": device.virtuals,
                "active_virtuals": device.active_virtuals,
                "own_virtual_id": self._own_virtual_id(device.id),
            }
        return await self.bare_request_success(response)

    async def post(self, request: web.Request) -> web.Response:
        """
        Handle POST request to create a new device.

        Args:
            request (web.Request): The incoming request object that contains the device `config` and `type`

        Returns:
            web.Response: The response containing the result of the request.
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        device_config = data.get("config")
        device_type = data.get("type")

        missing_attributes = []
        if device_config is None:
            missing_attributes.append("device_config")
        if device_type is None:
            missing_attributes.append("device_type")

        if missing_attributes:
            return await self.invalid_request(
                f"Required attributes {', '.join(missing_attributes)} were not provided"
            )
        try:
            device = await self._ledfx.devices.add_new_device(
                device_type, device_config
            )
        except ValidationError as err:
            return await self.validation_error(err)
        except ValueError as msg:
            # An odd reply of the device has always been told as a bad value.
            if (
                isinstance(msg, (OddReply, RefusedConfig))
                and msg.bad_answer is not None
            ):
                return await self.validation_error(msg.bad_answer, reason=str(msg))
            if isinstance(msg.__cause__, ValidationError):
                return await self.validation_error(msg.__cause__)
            error_message = f"Error creating device: {msg}"
            _LOGGER.warning("%s", error_message)
            return await self.invalid_request(error_message)

        response = {
            "status": "success",
            "payload": {
                "type": "success",
                "reason": f"Created device {device.name}",
            },
            "device": {
                "type": device.type,
                "config": device.config,
                "id": device.id,
                "virtuals": device.virtuals,
                "own_virtual_id": self._own_virtual_id(device.id),
            },
        }

        if device.type == "wled":
            # The device is added by now: a WLED that does not list the others
            # it knows must not turn that into an error.
            with contextlib.suppress(ValueError):
                nodes = await device.wled.get_nodes()
                if "nodes" in nodes:
                    response["nodes"] = nodes["nodes"]

        return await self.bare_request_success(response)
