import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.errors import ensure_writable
from ledfx.integrations.dmx_input import DMXInput

_LOGGER = logging.getLogger(__name__)


class DMXInputPauseEndpoint(RestEndpoint):
    """REST end-point for globally pausing (muting) a DMX Input integration.

    While paused, the Art-Net UDP listener keeps running and still replies
    to ArtPoll (so SoundSwitch stays "connected"), but no mapping is
    applied to any virtual/venue. The flag persists across restarts.

    PUT — set the paused state. Body: ``{"paused": true|false}``.
    """

    ENDPOINT_PATH = "/api/integrations/dmx_input/{integration_id}/pause"

    def _get_integration(self, integration_id: str) -> DMXInput | None:
        integration = self._ledfx.integrations.get(integration_id)
        return integration if isinstance(integration, DMXInput) else None

    async def put(self, integration_id: str, request: web.Request) -> web.Response:
        integration = self._get_integration(integration_id)
        if integration is None:
            return await self.invalid_request(
                f"Integration {integration_id} was not found or is not type dmx_input"
            )

        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        paused = data.get("paused")
        if not isinstance(paused, bool):
            return await self.invalid_request(
                'Required attribute "paused" must be true or false'
            )

        # Refused in safe mode before anything changes.
        ensure_writable(self._ledfx)
        integration.set_paused(paused)
        self._ledfx.integrations.store_data(integration_id)

        return await self.request_success(
            type="success",
            message=f"DMX Input {'paused' if integration.paused else 'resumed'}",
            data={"paused": integration.paused},
        )
