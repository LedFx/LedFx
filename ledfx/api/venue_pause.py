import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.api.venue import quoted_reason
from ledfx.errors import NotFound
from ledfx.venues import venue_payload

_LOGGER = logging.getLogger(__name__)


class VenuePauseEndpoint(RestEndpoint):
    """REST end-point for muting DMX Input takeover on a venue.

    Pausing also clears any active color-pad override on the venue,
    since both represent "this venue's manual takeover" to the operator.

    PUT — set the paused state. Body: ``{"paused": true|false}``.
    """

    ENDPOINT_PATH = "/api/venues/{venue_id}/pause"

    async def put(self, venue_id: str, request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        paused = data.get("paused")
        if not isinstance(paused, bool):
            return await self.invalid_request(
                'Required attribute "paused" must be true or false'
            )

        mgr = self._ledfx.venues
        try:
            venue = mgr.set_paused(venue_id, paused)
        except NotFound as err:
            return await self.invalid_request(quoted_reason(err))

        return await self.request_success(
            type="success",
            message=f"Venue '{venue_id}' {'paused' if venue.paused else 'resumed'}",
            data={"venue": venue_payload(venue_id, venue)},
        )
