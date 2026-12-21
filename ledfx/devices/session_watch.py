"""Notices that a device forgot the session its output opened.

A Nanoleaf streaming over UDP, a Twinkly and a Govee show LedFx's frames
only after a request made when the output opens (external control,
real-time mode, razer mode). They forget it when their power is cut, and a
Twinkly also when no frames reach it for a while. Their frames go over UDP,
so nothing fails: the device takes no notice of them, and stays dark or
shows its own effects.

So the output's device is asked, now and then, whether it still streams
(SessionWatch). When it forgot to, the device reports the output lost, and
the supervisor opens a new one. A device that someone turned off, or gave
to another app, is left alone.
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


class SessionAnswer(Enum):
    """What a device answers when asked whether it still streams."""

    STREAMS = "streams"
    # It is on, and does not tell whether it streams.
    MAY_STREAM = "may stream"
    # It does not, and that is nobody's doing: it has restarted, say.
    FORGOT = "forgot"
    # It does not. It may have stopped by itself, or for another app.
    STOPPED = "stopped"
    # It does not, as somebody turned it off or gave it to another app.
    GIVEN_AWAY = "given away"
    # It answered with something that can't be read, which tells nothing.
    UNCLEAR = "unclear"
    NO_ANSWER = "no answer"


class SessionWatch:
    """Asks a device whether its session still runs, from when it is made
    until stop() or until it calls report_forgotten, once. That is when the
    device answers

    - that it forgot, or
    - that it stopped, after it was away or LedFx sent it no frames for a
      while (paused), or
    - that it is on, after it was away: it may have been without power.

    Away means that unanswered_when_away questions in a row went without an
    answer: fewer are lost answers, on a weak Wi-Fi.

    A device that stops from one answer to the next was turned off, or taken
    over by another app. It is left alone from then on, whatever happens to
    it, until it streams again.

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
        *,
        unanswered_when_away: int,
    ) -> None:
        self._device_name = device_name
        self._ask = ask
        # How many frames the output was given so far.
        self._frames_sent = frames_sent
        self._report_forgotten = report_forgotten
        self._unanswered_when_away = unanswered_when_away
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
        given_away = False
        unanswered = 0
        # A whole period first, so that a device that forgets each time is not
        # opened again more often than that. Nor may a Govee be asked at once:
        # it can miss the command to stream when another follows on its heels.
        paused = await self._wait_while_streaming(CHECK_PERIOD_S)
        while True:
            answer = await self._ask()
            if answer is SessionAnswer.NO_ANSWER:
                unanswered += 1
                paused |= await self._wait_while_streaming(ASK_AGAIN_S)
                continue
            if answer is SessionAnswer.UNCLEAR:
                # As if it had not been asked: what was seen before still holds.
                paused |= await self._wait_while_streaming(CHECK_PERIOD_S)
                continue
            away = unanswered >= self._unanswered_when_away
            forgot = (
                answer is SessionAnswer.FORGOT
                or (answer is SessionAnswer.STOPPED and (away or paused))
                or (answer is SessionAnswer.MAY_STREAM and away)
            )
            if forgot and not given_away:
                return
            given_away = answer not in (
                SessionAnswer.STREAMS,
                SessionAnswer.MAY_STREAM,
            )
            unanswered = 0
            paused = await self._wait_while_streaming(CHECK_PERIOD_S)

    async def _wait_while_streaming(self, seconds: float) -> bool:
        """Wait seconds, and again until frames were sent meanwhile. Returns
        whether it had to wait again."""
        frames_before = self._frames_sent()
        waited_again = False
        while True:
            await asyncio.sleep(seconds)
            if self._frames_sent() != frames_before:
                return waited_again
            waited_again = True
