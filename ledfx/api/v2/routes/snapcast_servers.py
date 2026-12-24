"""v2 Snapcast servers: list, add, read, change and remove."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.network_audio_servers import ServerIdParam
from ledfx.api.v2.models.snapcast_servers import (
    SnapcastServer,
    SnapcastServerCreate,
    SnapcastServerUpdate,
    SnapcastServerUpdateView,
)
from ledfx.errors import ensure_writable

router = Router(tag="snapcast-servers")


@router.get("/snapcast-servers")
async def list_snapcast_servers(ledfx: LedFxDep) -> list[SnapcastServer]:
    """List the Snapcast servers LedFx can take its audio from."""
    return [
        SnapcastServer.of(server_id, server)
        for server_id, server in ledfx.snapcast_servers.all().items()
    ]


@router.post("/snapcast-servers", status=201)
async def create_snapcast_server(
    body: SnapcastServerCreate, ledfx: LedFxDep
) -> SnapcastServer:
    """Add a Snapcast server. It then is one of the audio devices.

    Its id is made from the name (lowercase, other characters as "-") and stays the
    same when the name changes. A name that another Snapcast server has is a 409.

    When `features.snapcast_flac` in GET /system is false, the server's stream
    must use the pcm codec: this LedFx can't decode flac, which is what
    snapserver uses unless it is set to another one.
    """
    ensure_writable(ledfx)
    servers = ledfx.snapcast_servers
    server_id = servers.add(body.name, body.model_dump(exclude={"name"}))
    return SnapcastServer.of(server_id, servers.get_or_raise(server_id))


@router.get("/snapcast-servers/{server_id}")
async def get_snapcast_server(
    server_id: ServerIdParam, ledfx: LedFxDep
) -> SnapcastServer:
    """Get a Snapcast server."""
    return SnapcastServer.of(server_id, ledfx.snapcast_servers.get_or_raise(server_id))


@router.patch("/snapcast-servers/{server_id}")
async def update_snapcast_server(
    server_id: ServerIdParam, body: Partial[SnapcastServerUpdate], ledfx: LedFxDep
) -> SnapcastServer:
    """Change a Snapcast server's name, its address, or the name it knows this LedFx by.

    Only the fields sent change. A name that another Snapcast server has is a 409.
    If LedFx is taking its audio from the server, it connects again with a new host,
    port or client_name.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    servers = ledfx.snapcast_servers
    stored = servers.get_or_raise(server_id)
    update = body.apply(
        SnapcastServerUpdateView.of(server_id, stored), view=SnapcastServerUpdateView
    ).model_dump()
    changes = {path[0]: update[path[0]] for path in body.changed}
    new_name = changes.pop("name", None)
    servers.update(server_id, changes, name=new_name)
    return SnapcastServer.of(server_id, servers.get_or_raise(server_id))


@router.delete("/snapcast-servers/{server_id}", status=204)
async def delete_snapcast_server(server_id: ServerIdParam, ledfx: LedFxDep) -> None:
    """Remove a Snapcast server. Its audio stops if LedFx is taking it."""
    ensure_writable(ledfx)
    ledfx.snapcast_servers.remove(server_id)
