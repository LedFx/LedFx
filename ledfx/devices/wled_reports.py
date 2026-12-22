"""What each WLED says of itself, asked only while someone watches."""

import asyncio
import logging
import time
from dataclasses import dataclass
from weakref import ReferenceType, WeakKeyDictionary, ref

from pydantic import BaseModel, ConfigDict, ValidationError

from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.wled import WLEDDevice, WLEDSender
from ledfx.loop_thread import assert_loop_thread, start_on_loop

_LOGGER = logging.getLogger(__name__)

# Whoever watches asks about once a second, not to the millisecond.
ASK_EVERY_S = 0.9
# An answer older than this says nothing of the light now.
ANSWER_LASTS_S = 3.0


def clock() -> float:
    return time.monotonic()


class _Part(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)


class WledLeds(_Part):
    fps: int | None = None
    count: int | None = None


class WledWifi(_Part):
    rssi: int | None = None
    signal: int | None = None


class WledInfo(_Part):
    """What LedFx shows of a WLED's /json/info."""

    ver: str | None = None
    name: str | None = None
    leds: WledLeds = WledLeds()
    wifi: WledWifi = WledWifi()


@dataclass(frozen=True)
class WledReport:
    """Of the last second or so."""

    info: WledInfo | None  # None: it hasn't answered, or no longer does
    sent_fps: float | None  # None: not counted yet, or nothing is open


@dataclass(frozen=True)
class _Count:
    """The frames that an output had sent at a time."""

    at: float
    # Weak: the output has the device, which would stay after its removal.
    output: ReferenceType[ConnectionlessOutput[WLEDSender]] | None
    frames: int


@dataclass
class _Asked:
    counted: _Count
    sent_fps: float | None = None
    asking: bool = False
    info: WledInfo | None = None
    answered_at: float = 0.0


class WledReports:
    """Asks a WLED while its reports are read, however many read them."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._asked: WeakKeyDictionary[WLEDDevice, _Asked] = WeakKeyDictionary()

    def latest(self, wled: WLEDDevice) -> WledReport:
        """What is known of the WLED now. It is asked again, for the next one
        who reads, when the last question was about a second ago. Loop only."""
        assert_loop_thread(self._loop)
        now = clock()
        asked = self._asked.get(wled)
        if asked is None:
            asked = self._asked[wled] = _Asked(_count(wled, now))
            self._ask(wled, asked)
        elif now - asked.counted.at >= ASK_EVERY_S:
            counted = _count(wled, now)
            asked.sent_fps = _sent_fps(asked.counted, counted)
            asked.counted = counted
            if not asked.asking:
                self._ask(wled, asked)
        fresh = now - asked.answered_at <= ANSWER_LASTS_S
        return WledReport(asked.info if fresh else None, asked.sent_fps)

    def _ask(self, wled: WLEDDevice, asked: _Asked) -> None:
        asked.asking = True
        start_on_loop(self._loop, self._keep_answer(wled, asked))

    async def _keep_answer(self, wled: WLEDDevice, asked: _Asked) -> None:
        try:
            asked.info = WledInfo.model_validate(await wled.wled.get_info())
        except (ValueError, ValidationError) as error:
            _LOGGER.debug("WLED %s says nothing of itself: %s", wled.name, error)
            asked.info = None
        finally:
            asked.asking = False
        asked.answered_at = clock()


def _count(wled: WLEDDevice, now: float) -> _Count:
    output = wled.open_output
    if output is None:
        return _Count(now, None, 0)
    return _Count(now, ref(output), output.frames_on_the_wire)


def _sent_fps(before: _Count, now: _Count) -> float | None:
    """None when the output is another one, or the count before is too old."""
    elapsed = now.at - before.at
    if now.output is None or now.output != before.output:
        return None
    if elapsed > ANSWER_LASTS_S:
        return None
    return (now.frames - before.frames) / elapsed
