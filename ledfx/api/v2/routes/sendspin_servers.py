"""v2 Sendspin servers: list, add, read, change and remove."""

import ledfx.sendspin
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.network_audio_servers import ServerIdParam
from ledfx.api.v2.models.sendspin_servers import (
    SendspinServer,
    SendspinServerCreate,
    SendspinServerUpdate,
    SendspinServerUpdateView,
    sends_back_shown_url,
)
from ledfx.errors import Unavailable, ensure_writable

router = Router(tag="sendspin-servers")


def _ensure_available() -> None:
    if not ledfx.sendspin.SENDSPIN_AVAILABLE:
        raise Unavailable("Sendspin")


@router.get("/sendspin-servers", errors=[Unavailable])
async def list_sendspin_servers(ledfx: LedFxDep) -> list[SendspinServer]:
    """List the Sendspin servers LedFx can take its audio from.

    Every route here answers 503 when this LedFx can't use Sendspin: it needs
    Python 3.12 or later and the aiosendspin package.
    """
    _ensure_available()
    return [
        SendspinServer.of(server_id, server)
        for server_id, server in ledfx.sendspin_servers.all().items()
    ]


@router.post("/sendspin-servers", status=201, errors=[Unavailable])
async def add_sendspin_server(
    body: SendspinServerCreate, ledfx: LedFxDep
) -> SendspinServer:
    """Add a Sendspin server. It then is one of the audio devices.

    Its id is made from the name (lowercase, other characters as "-") and
    stays the same. A name that gives the id of another server is a 409.
    """
    _ensure_available()
    ensure_writable(ledfx)
    servers = ledfx.sendspin_servers
    server_id = servers.add(body.name, body.server_url, body.client_name)
    return SendspinServer.of(server_id, servers.get_or_raise(server_id))


@router.get("/sendspin-servers/{server_id}", errors=[Unavailable])
async def get_sendspin_server(
    server_id: ServerIdParam, ledfx: LedFxDep
) -> SendspinServer:
    """Get a Sendspin server."""
    _ensure_available()
    return SendspinServer.of(server_id, ledfx.sendspin_servers.get_or_raise(server_id))


@router.patch("/sendspin-servers/{server_id}", errors=[Unavailable])
async def update_sendspin_server(
    server_id: ServerIdParam,
    body: Partial[SendspinServerUpdate],
    ledfx: LedFxDep,
) -> SendspinServer:
    """Change a Sendspin server's url, or the name it knows this LedFx by.

    Only the fields sent change. A server_url as GET shows it keeps the stored
    one, with its login or token. If LedFx is taking its audio from the
    server, it connects again with the new settings.
    """
    _ensure_available()
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    servers = ledfx.sendspin_servers
    stored = servers.get_or_raise(server_id)
    update = body.apply(stored, view=SendspinServerUpdateView).model_dump()
    changes = {path[0]: update[path[0]] for path in body.changed}
    sent = changes.get("server_url")
    if isinstance(sent, str) and sends_back_shown_url(sent, stored.server_url):
        del changes["server_url"]
    servers.update(server_id, changes)
    return SendspinServer.of(server_id, servers.get_or_raise(server_id))


@router.delete("/sendspin-servers/{server_id}", status=204, errors=[Unavailable])
async def remove_sendspin_server(server_id: ServerIdParam, ledfx: LedFxDep) -> None:
    """Remove a Sendspin server. Its audio stops if LedFx is taking it."""
    _ensure_available()
    ensure_writable(ledfx)
    ledfx.sendspin_servers.remove(server_id)
