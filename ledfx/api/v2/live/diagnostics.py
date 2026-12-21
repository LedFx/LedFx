"""How fast a virtual renders, and what its light says of itself."""

from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.ids import VirtualIdParam
from ledfx.api.v2.models.live import (
    ClientMessage,
    LightDiagnostics,
    Ok,
    VirtualDiagnostics,
)
from ledfx.events import Event, PhysicalLight, VirtualDiagEvent

live = LiveRouter(tag="diagnostics")


class SubscribeVirtualDiagnostics(ClientMessage):
    """Hear once a second how fast a virtual renders.

    Only while it runs an effect whose setting diag is on: without it nothing
    is measured, and nothing is sent.
    """

    type: Literal["subscribe_virtual_diagnostics"]
    virtual_id: VirtualIdParam


@live.on(sends=[VirtualDiagnostics])
def subscribe_virtual_diagnostics(
    message: SubscribeVirtualDiagnostics, connection: Connection, ledfx: LedFxDep
) -> Ok:
    ledfx.virtuals.get_or_raise(message.virtual_id)

    def send(event: VirtualDiagEvent) -> None:
        diagnostics = VirtualDiagnostics(
            id=message.id,
            fps=event.fps,
            render_ms_average=event.r_avg * 1000,
            render_ms_min=event.r_min * 1000,
            render_ms_max=event.r_max * 1000,
            cycle_ms=event.cycle * 1000,
            sleep_ms=event.sleep * 1000,
            light=_light(event.phy),
        )
        connection.send_newest(message.id, diagnostics.as_json())

    connection.on_close(
        ledfx.events.add_listener(
            send, Event.VIRTUAL_DIAG, {"virtual_id": message.virtual_id}
        )
    )
    return Ok(id=message.id)


def _light(phy: PhysicalLight) -> LightDiagnostics | None:
    if all(value is None for value in phy.values()):
        return None
    return LightDiagnostics(
        fps=phy["fps"],
        firmware_version=phy["ver"],
        pixel_count=phy["n"],
        name=phy["name"],
        rssi_dbm=phy["rssi"],
        signal_percent=phy["qual"],
    )
