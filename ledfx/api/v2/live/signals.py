"""What a setting can follow in the sound: bass, beat, kick and so on."""

import asyncio
import timeit
from collections.abc import Callable
from typing import Annotated, Literal, get_args

from pydantic import Field

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.ids import DraftIdParam
from ledfx.api.v2.models.live import ClientMessage, Ok, SoundSignals
from ledfx.drafts import DraftSound
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.made_up_sound import made_up_sound
from ledfx.effect_builder.sources import SourceName

live = LiveRouter(tag="signals")


_ALL_SOURCES: frozenset[SourceName] = frozenset(get_args(SourceName))
_Sources = Annotated[
    list[SourceName], Field(min_length=1, max_length=len(_ALL_SOURCES))
]


class SubscribeSignals(ClientMessage):
    """Hear what a setting can follow in the sound.

    The sources are those of GET /effect-node-types, as they come from the sound: a
    setting that follows one takes its own time to rise and to fall. They come only
    while LedFx listens to sound, which it does while an effect needs it. With a
    draft_id it is what that draft hears, so also a made-up beat, until the draft
    ends. Only the newest message waits for a slow client.
    """

    type: Literal["subscribe_signals"]
    sources: _Sources | None = Field(
        default=None, description="Null for all. LedFx works out only these."
    )
    draft_id: DraftIdParam | None = None
    fps: Annotated[int, Field(ge=1, le=120)] = Field(
        default=30,
        description="The most messages a second. The ok says what it gets.",
    )


@live.on(sends=[SoundSignals])
def subscribe_signals(
    message: SubscribeSignals, connection: Connection, ledfx: LedFxDep
) -> Ok:
    sources = frozenset(message.sources or _ALL_SOURCES)
    fps = ledfx.spectrum.fps_of(message.fps)

    def send(signals: Signals) -> None:
        shown = SoundSignals.of(message.id, signals, sources)
        connection.send_newest(message.id, shown.as_json())

    if message.draft_id is None:
        connection.on_close(ledfx.signals.watch(sources, fps, send))
        return Ok(id=message.id, fps=fps)

    drafts, draft_id = ledfx.drafts, message.draft_id
    drafts.get_or_raise(draft_id)

    def send_live(signals: Signals) -> None:
        if drafts.sound_of(draft_id) is DraftSound.LIVE:
            send(signals)

    def send_test() -> None:
        sound = drafts.sound_of(draft_id)
        if sound is DraftSound.TEST:
            send(made_up_sound(timeit.default_timer()))
        elif sound is None:  # the draft has ended: there is nothing more to send
            stop()

    def stop() -> None:
        stop_listening()
        stop_looking()

    stop_listening = ledfx.signals.watch(sources, fps, send_live)
    stop_looking = _call_every(1 / fps, send_test, ledfx.loop)
    connection.on_close(stop)
    return Ok(id=message.id, fps=fps)


def _call_every(
    interval_s: float, call: Callable[[], None], loop: asyncio.AbstractEventLoop
) -> Callable[[], None]:
    """Call call now and every interval_s, until the returned function is called."""

    def turn() -> None:
        nonlocal timer
        timer = loop.call_later(interval_s, turn)
        call()

    timer: asyncio.Handle = loop.call_soon(turn)
    return lambda: timer.cancel()
