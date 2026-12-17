import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.utils import resolve_audio_config
from ledfx.configuration.models import AudioInputConfig
from ledfx.effects import audio
from ledfx.effects.audio import AudioInputSource

_LOGGER = logging.getLogger(__name__)

""" Work In Progress """


class AudioDevicesEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/audio/devices"

    _audio = None

    async def get(self) -> web.Response:
        """
        Get list of audio devices using sound device

        Returns:
            web.Response: The response containing the list of audio devices and the active device index.
        """
        audio_config = resolve_audio_config(
            AudioInputConfig, self._ledfx.config.audio.model_dump()
        )

        response = {}
        response["active_device_index"] = audio_config["audio_device"]
        response["active_device_name"] = (
            ""
            if audio.SENDSPIN_ONLY and audio_config["audio_device"] is None
            else audio_config["audio_device_name"]
        )
        response["devices"] = AudioInputSource.input_devices()
        return await self.bare_request_success(response)

    async def put(self, request: web.Request) -> web.Response:
        """
        Set audio device to use as input.

        Args:
            request (web.Request): The request object containing the new device `index`.

        Returns:
            web.Response: The HTTP response object.

        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        index = data.get("audio_device")
        if index is None:
            return await self.invalid_request(
                "Required attribute 'audio_device' was not provided"
            )

        # Safe mode and an index that is no input device are refused with
        # their reason (RestEndpoint.handler answers the error).
        self._ledfx.audio_service.select_device(index)
        return await self.request_success()
