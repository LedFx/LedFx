"""subscribe_changes: which resources to read again."""

from typing import Annotated, Literal

from pydantic import Field

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.live import Changes, ClientMessage, Ok
from ledfx.api.v2.resource_notices import event_types_about, notices_of
from ledfx.events import Event, Resource

live = LiveRouter(tag="changes")


class SubscribeChanges(ClientMessage):
    """Hear which resources change.

    To miss nothing, wait for the ok and then read the resources over REST;
    after a reconnect, do the same again. A notice has no values: read the
    resource again. Fields worked out from another resource follow that one:
    a scene's and a preset's active, and a device's virtuals and
    active_virtuals, change with a virtual, and the effect a scene takes from
    a preset with that preset. They get no notice of their own.
    """

    type: Literal["subscribe_changes"]
    resources: (
        Annotated[list[Resource], Field(min_length=1, max_length=len(Resource))] | None
    ) = Field(default=None, description="Null for all of them")


@live.on(sends=[Changes])
def subscribe_changes(
    message: SubscribeChanges, connection: Connection, ledfx: LedFxDep
) -> Ok:
    wanted = frozenset(message.resources or Resource)

    def send_notices(event: Event) -> None:
        notices = [n for n in notices_of(event) if n.resource in wanted]
        connection.send_changes(message.id, notices)

    for event_type in event_types_about(wanted):
        connection.on_close(ledfx.events.add_listener(send_notices, event_type))
    return Ok(id=message.id)
