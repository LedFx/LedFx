"""Notices that a device forgot the session its output opened.

A Nanoleaf streaming over UDP, a Twinkly and a Govee show LedFx's frames
only after a request made when the output opens (external control,
real-time mode, razer mode). They forget it when their power is cut, and a
Nanoleaf and a Twinkly when another app takes them over. Their frames go
over UDP, so nothing fails: the device takes no notice of them, and stays
dark or shows its own effects.

So the output's device is asked, now and then, whether it still streams
(SessionWatch). When it does not, the device reports the output lost, and
the supervisor opens a new one.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import Enum

_LOGGER = logging.getLogger(__name__)

# Seconds between two questions, and so between two reopens.
CHECK_PERIOD_S = 5.0
# Seconds until a device that did not answer is asked again.
ASK_AGAIN_S = 1.0
# Questions in a row without an answer after which a device counts as
# having been away. Fewer are lost answers, on a weak Wi-Fi.
UNANSWERED_WHEN_AWAY = 3


class SessionAnswer(Enum):
    """What a device answers when asked whether it still streams."""

    STREAMS = "streams"
    # It does something else, or cannot tell.
    DOES_NOT_SAY_SO = "does not say so"
    NO_ANSWER = "no answer"


class SessionWatch:
    """Asks a device whether its session still runs, from when it is made
    until stop() or until it calls report_forgotten, once. That is when the
    device answers but does not say that it streams, and

    - it said so before, or
    - it was away: it may have been without power. A device that can never
      tell (a Govee) is reported for this alone.

    A device that gets no frames is not asked: a Twinkly leaves real-time
    mode by itself while LedFx is paused, and would do so again after every
    reopen. Loop only."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        device_name: str,
        ask: Callable[[], Awaitable[SessionAnswer]],
        frames_sent: Callable[[], int],
        report_forgotten: Callable[[], None],
    ) -> None:
        self._device_name = device_name
        self._ask = ask
        # How many frames the output was given so far.
        self._frames_sent = frames_sent
        self._report_forgotten = report_forgotten
        self._watching = loop.create_task(self._watch())

    async def stop(self) -> None:
        """Stop asking, and wait for a question in flight to end."""
        self._watching.cancel()
        # Waits without raising its cancellation here.
        await asyncio.wait({self._watching})

    async def _watch(self) -> None:
        try:
            await self._wait_until_forgotten()
        except Exception:
            _LOGGER.exception(
                "Device %s: asking whether it still streams failed", self._device_name
            )
            return
        self._report_forgotten()

    async def _wait_until_forgotten(self) -> None:
        said_it_streams = False
        unanswered = 0
        # Not at once: a Govee can miss the command to stream when another
        # follows on its heels.
        await self._wait_while_streaming(ASK_AGAIN_S)
        while True:
            answer = await self._ask()
            if answer is SessionAnswer.NO_ANSWER:
                unanswered += 1
                await self._wait_while_streaming(ASK_AGAIN_S)
                continue
            if answer is SessionAnswer.STREAMS:
                said_it_streams = True
            elif said_it_streams or unanswered >= UNANSWERED_WHEN_AWAY:
                return
            unanswered = 0
            await self._wait_while_streaming(CHECK_PERIOD_S)

    async def _wait_while_streaming(self, seconds: float) -> None:
        """Wait seconds, and again until frames were sent meanwhile."""
        frames_before = self._frames_sent()
        while True:
            await asyncio.sleep(seconds)
            if self._frames_sent() != frames_before:
                return
