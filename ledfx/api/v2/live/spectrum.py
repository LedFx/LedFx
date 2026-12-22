"""The spectrum of the sound that LedFx hears."""

from typing import Annotated, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.live import BinaryMessage, ClientMessage, Ok, SpectrumBands

live = LiveRouter(tag="spectrum")

SPECTRUM_FRAME = BinaryMessage(
    kind=2,
    name="SpectrumFrame",
    summary="How loud each band of the sound is now.",
    data="a 32-bit float for each band, from low to high: 0 in silence, and rarely"
    " above 1. One row, with a column for each band.",
    data_type="float32",
    values_per_cell=1,
)


class SubscribeSpectrum(ClientMessage):
    """Hear how loud each band of the sound is.

    The bands and their loudness are what the effects work with. They come only
    while LedFx listens to sound, which it does while an effect needs it. Only
    the newest frame waits for a slow client.
    """

    type: Literal["subscribe_spectrum"]
    fps: Annotated[int, Field(ge=1, le=120)] = Field(
        default=30,
        description="The most frames a second. The ok says what it gets.",
    )


@live.on(sends=[SpectrumBands, SPECTRUM_FRAME])
def subscribe_spectrum(
    message: SubscribeSpectrum, connection: Connection, ledfx: LedFxDep
) -> Ok:
    told: NDArray[np.integer] | None = None

    def send(levels: NDArray[np.floating], frequencies: NDArray[np.integer]) -> None:
        nonlocal told
        if frequencies is not told:
            told = frequencies
            bands = SpectrumBands(id=message.id, frequencies_hz=frequencies.tolist())
            connection.send(bands)
        data = levels.astype("<f4").tobytes()
        frame = SPECTRUM_FRAME.pack(message.id, 1, len(levels), data)
        connection.send_newest(message.id, frame)

    connection.on_close(ledfx.spectrum.watch(message.fps, send))
    return Ok(id=message.id, fps=ledfx.spectrum.fps_of(message.fps))
