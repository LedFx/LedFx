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
    resource again.

    What changes all the time, such as a light while somebody moves a slider, has a
    notice four times a second at most. The last one always comes.

    Some notices follow from other changes, up to a quarter of a second later: a
    scene has one too when it becomes active or no longer is, a preset (by its
    effect type) when a light begins or ceases to show it, a device when its
    virtual_ids or active_virtual_ids change or its hub's trouble does, a hub when
    what LedFx knows of it changes, a set of pads when its pad_not_shown_on changes,
    and an integration when a lit_by_ledfx in its devices does.

    What a scene or a virtual shows of a preset follows that preset, and has no
    notice of its own. Nor has the time left of a playlist's scene. A virtual that
    LedFx switched off for another one says so itself, in off_because.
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
    connection.on_close(ledfx.derived_changes.watch(wanted))
    return Ok(id=message.id)
