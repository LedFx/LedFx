import logging
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Venue, VenueColorPads, replace_model
from ledfx.errors import InUse, NotFound, ensure_writable
from ledfx.integrations.dmx_input import compute_dmx_mapped
from ledfx.venues import rainbow_pads, venue_payload

_LOGGER = logging.getLogger(__name__)


def quoted_reason(err: NotFound) -> str:
    """How PUT and the override answer for a venue that isn't there: with
    quotes around the reason, which was once the text of a KeyError."""
    return repr(str(err))


def _color_pads(sent: object, venue: Venue) -> VenueColorPads:
    """The pads after a PUT with color_pads. Without exactly one pad per cell
    they are reset to the rainbow: the UI resizes a grid by sending its old
    pads with the new size."""
    if not isinstance(sent, dict):
        raise ValueError('"color_pads" must be an object')  # noqa: TRY004
    grid = rainbow_pads(
        rows=sent.get("rows", venue.color_pads.rows),
        cols=sent.get("cols", venue.color_pads.cols),
    )
    if "pads" not in sent or len(sent["pads"]) != len(grid.pads):
        return grid
    # Checked in a venue: the errors name a pad as color_pads.pads.<index>.
    pads = {"rows": grid.rows, "cols": grid.cols, "pads": list(sent["pads"])}
    return replace_model(venue, color_pads=pads).color_pads


class VenueEndpoint(RestEndpoint):
    """REST end-point for a single venue: read, update, delete, manage members."""

    ENDPOINT_PATH = "/api/venues/{venue_id}"

    async def get(self, venue_id: str) -> web.Response:
        """Get a venue by ID."""
        venue = self._ledfx.venues.get_or_raise(venue_id)
        _, dmx_mapped_venue_ids = compute_dmx_mapped(self._ledfx)
        return await self.bare_request_success(
            {
                "venue": {
                    **venue_payload(venue_id, venue),
                    "dmx_mapped": venue_id in dmx_mapped_venue_ids,
                }
            }
        )

    async def put(self, venue_id: str, request: web.Request) -> web.Response:
        """Update venue name, grid dimensions, or manage virtual membership.

        Supported body variants:

        Update name / grid::

            { "name": "...", "color_pads": { "rows": N, "cols": M } }

        Add a virtual::

            { "action": "add_virtual", "virtual_id": "..." }

        Remove a virtual::

            { "action": "remove_virtual", "virtual_id": "..." }
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        action = data.get("action")
        virtual_id = data.get("virtual_id")
        if action in ("add_virtual", "remove_virtual") and not virtual_id:
            return await self.invalid_request(f'"virtual_id" required for {action}')

        mgr = self._ledfx.venues
        ensure_writable(self._ledfx)
        try:
            venue = mgr.get_or_raise(venue_id)
        except NotFound as err:
            return await self.invalid_request(quoted_reason(err))

        try:
            if action == "add_virtual":
                venue = mgr.add_virtual(venue_id, VirtualIdStr(virtual_id))
                message = f"Added virtual '{virtual_id}' to venue '{venue_id}'"
            elif action == "remove_virtual":
                venue = mgr.remove_virtual(venue_id, VirtualIdStr(virtual_id))
                message = f"Removed virtual '{virtual_id}' from venue '{venue_id}'"
            else:
                venue = mgr.update(
                    venue_id,
                    name=str(data["name"]) if "name" in data else None,
                    color_pads=(
                        _color_pads(data["color_pads"], venue)
                        if "color_pads" in data
                        else None
                    ),
                )
                message = f"Updated venue '{venue_id}'"
        except InUse as err:
            return await self.invalid_request(
                f"Virtual '{virtual_id}' already belongs to venue '{err.holder_id}'"
            )
        except ValidationError as err:
            return await self.validation_error(err)
        except Exception as e:  # noqa: BLE001 - reported to the client, as before
            _LOGGER.warning("Venue update error: %s", e)
            return await self.invalid_request(str(e))

        return await self.request_success(
            type="success",
            message=message,
            data={"venue": venue_payload(venue_id, venue)},
        )

    async def delete(self, venue_id: str) -> web.Response:
        """Delete a venue."""
        self._ledfx.venues.delete(venue_id)
        return await self.request_success(
            type="success", message=f"Deleted venue '{venue_id}'"
        )
