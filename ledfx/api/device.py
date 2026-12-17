import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.api.virtual import make_virtual_response
from ledfx.errors import ensure_writable

_LOGGER = logging.getLogger(__name__)


class DeviceEndpoint(RestEndpoint):
    """REST end-point for querying and managing devices"""

    ENDPOINT_PATH = "/api/devices/{device_id}"

    async def get(self, device_id) -> web.Response:
        """
        Get the configuration of a device.

        Args:
            device_id (str): The ID of the device.

        Returns:
            web.Response: The response containing the device configuration.
        """
        device = self._ledfx.devices.get(device_id)
        if device is None:
            return await self.invalid_request(f"Device {device_id} was not found")

        response = device.config
        return await self.bare_request_success(response)

    async def put(self, device_id, request) -> web.Response:
        """
        Update the configuration of a device.

        Args:
            device_id (str): The ID of the device.
            request (web.Request): The request object containing device `config`.

        Returns:
            web.Response: The response indicating the success or failure of the update.
        """
        device = self._ledfx.devices.get(device_id)
        if device is None:
            return await self.invalid_request(f"Device with ID {device_id} not found")

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        device_config = data.get("config")
        if device_config is None:
            return await self.invalid_request(
                "Required attribute 'config' was not provided"
            )
        if not isinstance(device_config, dict):
            return await self.invalid_request("'config' must be an object")
        _LOGGER.debug("Updating device %s with config %s", device_id, device_config)

        try:
            device.update_config(device_config, runtime=True)
        except ValidationError as err:
            return await self.validation_error(err)
        except ValueError as msg:
            error_message = f"Error updating device {device_id}: {msg}"
            _LOGGER.warning(error_message)
            return await self.invalid_request(error_message)
        # Update and save the configuration
        # Persist the merged, validated config: a partial PUT must not drop keys.
        entry = self._ledfx.config_store.device_entry(device_id)
        if entry is not None:
            entry.config = device.config.as_dict()
        self._ledfx.config_store.request_save()
        return await self.request_success()

    async def post(self, device_id, request) -> web.Response:
        """
        Handle POST request for a device.

        Args:
            device_id (str): The ID of the device.
            request (web.Request): The request object. Not currently used.

        Returns:
            web.Response: The response object.
        """
        if device_id is None:
            return await self.invalid_request("No `device_id` provided")
        device = self._ledfx.devices.get(device_id)
        if device is None:
            error_message = f"Device with ID {device_id} not found"
            _LOGGER.info(error_message)
            return await self.invalid_request(error_message)

        try:
            if device.type == "wled":
                await device.resolve_address()

            response = {"status": "success", "virtuals": {}}
            response["paused"] = self._ledfx.virtuals._paused
            for virtual in self._ledfx.virtuals.values():
                response["virtuals"][virtual.id] = make_virtual_response(virtual)

        except ValueError as msg:  # includes pydantic's ValidationError
            error_message = f"Error creating device {device_id}: {msg}"
            _LOGGER.warning(error_message)
            return await self.internal_error(error_message, "error")

        device.activate()
        return await self.bare_request_success(response)

    async def delete(self, device_id) -> web.Response:
        """
        Deletes a device with the specified device_id.

        Args:
            device_id (str): The ID of the device to be deleted.

        Returns:
            web.Response: The response indicating the success or failure of the delete operation.
        """
        if device_id is None:
            return await self.invalid_request("No device ID provided")
        device = self._ledfx.devices.get(device_id)
        if device is None:
            error_message = f"Device with ID {device_id} not found"
            _LOGGER.info(error_message)
            return await self.invalid_request(error_message)

        # Refused in safe mode, as removing a virtual is: nothing could be saved.
        ensure_writable(self._ledfx)
        # TODO: this function does not exist, no one calls this API!
        # TODO: see https://github.com/LedFx/LedFx/issues/1226
        # device.clear_effect()
        device.remove_from_virtuals()
        self._ledfx.devices.destroy(device_id)

        # Update and save the configuration
        self._ledfx.config.devices = [
            device for device in self._ledfx.config.devices if device.id != device_id
        ]
        self._ledfx.config_store.request_save()
        return await self.request_success()
