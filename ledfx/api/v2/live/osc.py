"""The messages of buttons and faders, as OSC control hears them."""

from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.ids import IntegrationIdParam
from ledfx.api.v2.models.live import ClientMessage, Ok, Osc
from ledfx.api.v2.models.osc_control import LiveOsc
from ledfx.events import Event, OscHeardEvent
from ledfx.integrations.osc_control import OSCControl, OscLive

live = LiveRouter(tag="osc")


class SubscribeOsc(ClientMessage):
    """Follow the OSC messages that OSC control hears.

    What it heard last comes at once, and then all of it again whenever something
    changes, at most ten times a second.
    """

    type: Literal["subscribe_osc"]
    integration_id: IntegrationIdParam


@live.on(sends=[Osc])
def subscribe_osc(message: SubscribeOsc, connection: Connection, ledfx: LedFxDep) -> Ok:
    sent = ledfx.integrations.loaded_of_type(message.integration_id, OSCControl).live()

    def send(heard: OscLive) -> None:
        osc = Osc(id=message.id, osc=LiveOsc.of(heard))
        connection.send_newest(message.id, osc.as_json())

    def send_if_new(event: OscHeardEvent) -> None:
        nonlocal sent
        if event.live != sent:
            sent = event.live
            send(sent)

    # By its id: after a change of its settings, another object listens.
    connection.on_close(
        ledfx.events.add_listener(
            send_if_new, Event.OSC_HEARD, {"integration_id": message.integration_id}
        )
    )
    send(sent)
    return Ok(id=message.id)
