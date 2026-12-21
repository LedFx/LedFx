"""GET /websocket: everything live, over one websocket."""

from aiohttp import web

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LIVE_KEY
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.core.router import Binary, Router
from ledfx.errors import Unavailable

router = Router(tag="live")


# OpenAPI can't describe what goes over a websocket.
@router.get("/websocket", status=101, responses={101: Binary("")}, in_schema=False)
async def open_websocket(request: web.Request, ledfx: LedFxDep) -> web.StreamResponse:
    """Open the websocket (see ledfx/api/v2/live/ for its messages)."""
    if ledfx.stopping:
        raise Unavailable("The websocket")
    return await Connection(ledfx, request, request.app[LIVE_KEY]).run()
