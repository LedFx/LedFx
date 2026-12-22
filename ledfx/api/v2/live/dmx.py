"""The channels of a lighting desk, as a DMX input hears them."""

from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.dmx_input import LiveDmx
from ledfx.api.v2.models.ids import IntegrationIdParam
from ledfx.api.v2.models.live import ClientMessage, Dmx, Ok
from ledfx.api.v2.routes.integration_mappings import dmx_input_of
from ledfx.events import DmxHeardEvent, Event

live = LiveRouter(tag="dmx")


class SubscribeDmx(ClientMessage):
    """Follow the DMX that a DMX input hears.

    What it heard last comes at once, and then all its universes again whenever
    a value changes, at most as often as its setting update_fps says.
    """

    type: Literal["subscribe_dmx"]
    integration_id: IntegrationIdParam


@live.on(sends=[Dmx])
def subscribe_dmx(message: SubscribeDmx, connection: Connection, ledfx: LedFxDep) -> Ok:
    sent = dmx_input_of(ledfx, message.integration_id).get_live_dmx()

    def send(universes: dict[str, list[int]]) -> None:
        shown = LiveDmx.of(universes).universes
        dmx = Dmx(id=message.id, universes=shown)
        connection.send_newest(message.id, dmx.as_json())

    def send_if_new(event: DmxHeardEvent) -> None:
        nonlocal sent
        if event.universes != sent:
            sent = event.universes
            send(sent)

    # By its id: after a change of its settings, another object listens.
    connection.on_close(
        ledfx.events.add_listener(
            send_if_new, Event.DMX_HEARD, {"integration_id": message.integration_id}
        )
    )
    send(sent)
    return Ok(id=message.id)
