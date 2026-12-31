"""Pictures from a client, for the lights."""

from typing import Literal

import numpy as np
from pydantic import Field

from ledfx.api.v2.core.allowance import Allowance
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.core.problem import ProblemError
from ledfx.api.v2.models.live import (
    BinaryHeader,
    BinaryMessage,
    ClientMessage,
    GivenName,
    Ok,
)
from ledfx.client_log import RateLimited
from ledfx.events import FrontendVisualiserDataEvent
from ledfx.messages import Message

live = LiveRouter(tag="pictures")

# Of a larger one, receiving it 60 times a second would hold up the lights.
MOST_PIXELS = 256 * 256
MOST_PER_SECOND = 60
# More than the limit says: the clocks of two computers differ.
_TAKEN_PER_SECOND = MOST_PER_SECOND * 1.1
_TAKEN_AT_ONCE = MOST_PER_SECOND // 4

PICTURE = BinaryMessage(
    kind=4,
    name="Picture",
    summary="The next picture.",
    data="the red, green and blue of each pixel, row by row from the top left: at most"
    " 65536 pixels, such as 256 rows of 256.",
    data_type="uint8",
    values_per_cell=3,
)


class OpenPictureStream(ClientMessage):
    """Send pictures to the lights that have the Frontend effect.

    The effect fits a picture to its lights. It shows one stream at a time: the first
    that sends a picture, until that has sent none for 3 seconds and another one does.
    It keeps the last picture when the stream ends, by a close of this id or with its
    connection.

    Send at most 60 pictures a second of up to 65536 pixels, and no larger ones than the
    lights need. LedFx leaves out what is over that, and says so with an error once a
    second at most.
    """

    type: Literal["open_picture_stream"]
    name: GivenName = Field(description="What people call this stream")


@live.on(takes=[PICTURE])
def open_picture_stream(
    message: OpenPictureStream, connection: Connection, ledfx: LedFxDep
) -> Ok:
    allowance = Allowance(_TAKEN_PER_SECOND, _TAKEN_AT_ONCE)

    def take(header: BinaryHeader, picture: bytes) -> None:
        rows, columns = header.rows, header.columns
        if not 1 <= rows * columns <= MOST_PIXELS:
            told = Message(
                "picture_size_wrong",
                "A picture must have 1 to {most} pixels",
                most=MOST_PIXELS,
            )
            raise ProblemError(422, "validation", told)
        if not allowance.take():
            raise RateLimited(
                Message(
                    "pictures_too_fast",
                    "LedFx accepts at most {most} pictures a second, so it skips some",
                    most=MOST_PER_SECOND,
                )
            )
        pixels = np.frombuffer(PICTURE.data_of(picture), np.uint8)
        ledfx.events.fire_event(
            FrontendVisualiserDataEvent(
                vis_id=message.name,
                pixels=pixels.reshape(rows, columns, 3),
                shape=(rows, columns),
                # The effect follows one of these: here a stream, and not all of a
                # client's.
                client_id=f"{connection.client_id}/{message.id}",
            )
        )

    connection.on_binary(PICTURE, take)
    return Ok(id=message.id)
