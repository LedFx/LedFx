"""The button or the fader that somebody uses, to choose what it does."""

from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.control_mappings import UsedControl
from ledfx.api.v2.models.live import ClientMessage, ControlInUse, Ok
from ledfx.controls.finding import Used

live = LiveRouter(tag="controls")


class SubscribeControls(ClientMessage):
    """Find the button or the fader that somebody uses from now on.

    Nothing comes until somebody uses one, over OSC or on a lighting desk. Then LedFx
    tells of that one, whenever it sends something else. What sends by itself is left
    out: OSC messages that came in the 2 seconds before, and channels of a desk that go
    on moving as they did until now.

    When something moves on a desk and none of it can be named, one message says so. That
    is so beside a chase until somebody moves a fader.

    What runs on a desk can still look like a hand. So show people what was found before
    you set it up, and go on reading: when somebody moves another channel later, or
    something that sends OSC, a message names that one instead. One that sends OSC stays.
    Close the subscription to end the search, and subscribe again to find another.
    """

    type: Literal["subscribe_controls"]


@live.on(sends=[ControlInUse])
def subscribe_controls(
    message: SubscribeControls, connection: Connection, ledfx: LedFxDep
) -> Ok:
    def tell(used: Used | None) -> None:
        shown = None if used is None else UsedControl.of(used)
        in_use = ControlInUse(id=message.id, used=shown)
        connection.send_newest(message.id, in_use.as_json())

    connection.on_close(ledfx.controls.find(tell))
    return Ok(id=message.id)
