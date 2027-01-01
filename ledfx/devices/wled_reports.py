"""What each WLED says of itself, asked only while someone watches."""

import asyncio
import logging
import math
import time
from dataclasses import dataclass
from weakref import ReferenceType, WeakKeyDictionary, ref

from pydantic import BaseModel, ConfigDict

from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.wled import WledAnswer, WLEDDevice, WledInfo, WLEDSender
from ledfx.loop_thread import assert_loop_thread, start_on_loop

_LOGGER = logging.getLogger(__name__)

# A small controller that is busy with frames, maybe on a bad Wi-Fi. It has answered, or
# LedFx has given up, long before the next question.
ASK_EVERY_S = 10.0
# Until the next one is there, also when that takes a while.
ANSWER_LASTS_S = 15.0
# All its settings are a long answer, and people hardly ever change them.
ASK_SETTINGS_EVERY_S = 600.0
# LedFx's own count costs the WLED nothing. Whoever watches reads it about once a
# second, not to the millisecond.
COUNT_EVERY_S = 0.9
# Whoever hasn't read for longer has stopped watching.
WATCHED_FOR_S = 3.0


def clock() -> float:
    return time.monotonic()


class _Part(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)


class WledWifiSettings(_Part):
    sleep: bool | None = None


class WledSettings(_Part):
    """What LedFx shows of a WLED's /json/cfg."""

    wifi: WledWifiSettings = WledWifiSettings()


@dataclass(frozen=True)
class WledReport:
    """What a WLED said in the last seconds, and what it was sent in the last one."""

    info: WledInfo | None  # None: it hasn't answered, or no longer does
    sent_fps: float | None  # None: not counted yet, or nothing is open
    settings: WledSettings | None  # None: as info, or it doesn't tell them


@dataclass(frozen=True)
class _Count:
    """The frames that an output had sent at a time."""

    at: float
    # Weak: the output has the device, which would stay after its removal.
    output: ReferenceType[ConnectionlessOutput[WLEDSender]] | None
    frames: int


@dataclass
class _Watched:
    counted: _Count
    # Since somebody watches, and LedFx has sent for a second: what the WLED said before
    # of its frames isn't about these.
    since: float
    sent_fps: float | None = None
    asked_at: float = -math.inf
    silent_since: float | None = None  # None: it answered, or wasn't asked yet
    settings: WledSettings | None = None
    settings_asked_at: float = -math.inf

    def count_again(self, counted: _Count) -> None:
        sent_fps = _sent_fps(self.counted, counted)
        if self.sent_fps is None and sent_fps is not None:
            self.since = counted.at
        self.sent_fps = sent_fps
        self.counted = counted

    def is_question_due(self, answer: WledAnswer | None, now: float) -> bool:
        if now - self.asked_at < ASK_EVERY_S or self._is_silent(answer):
            return False
        if answer is None or answer.at < self.since:
            return True
        return now - answer.at >= ASK_EVERY_S

    def _is_silent(self, answer: WledAnswer | None) -> bool:
        """Whether its probe hasn't reached it either since it didn't answer."""
        if self.silent_since is None:
            return False
        return answer is None or answer.at <= self.silent_since

    def report(self, answer: WledAnswer | None, now: float) -> WledReport:
        info = None
        if (
            answer is not None
            and now - answer.at <= ANSWER_LASTS_S
            and not self._is_silent(answer)
        ):
            is_of_these_frames = answer.at >= self.since
            info = answer.info if is_of_these_frames else answer.info.without_fps()
        settings = None if info is None else self.settings
        return WledReport(info, self.sent_fps, settings)


class WledReports:
    """Asks a WLED while its reports are read, however many read them."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._watched: WeakKeyDictionary[WLEDDevice, _Watched] = WeakKeyDictionary()

    def latest(self, wled: WLEDDevice) -> WledReport:
        """What is known of the WLED now. It is asked again, for the next one who
        reads, when its last answer was about ten seconds ago. One that doesn't
        answer is left alone until its probe has reached it. Loop only."""
        assert_loop_thread(self._loop)
        now = clock()
        watched = self._watched.get(wled)
        if watched is None or now - watched.counted.at > WATCHED_FOR_S:
            asked_at = -math.inf if watched is None else watched.asked_at
            watched = _Watched(_count(wled, now), since=now, asked_at=asked_at)
            self._watched[wled] = watched
        elif now - watched.counted.at >= COUNT_EVERY_S:
            watched.count_again(_count(wled, now))
            if watched.is_question_due(wled.last_answer, now):
                watched.asked_at = now
                start_on_loop(self._loop, _ask(wled, watched))
        return watched.report(wled.last_answer, now)


async def _ask(wled: WLEDDevice, watched: _Watched) -> None:
    try:
        said = await wled.wled.get_info()
        wled.keep_answer(said, clock())
    except ValueError as error:
        _LOGGER.debug("WLED %s says nothing of itself: %s", wled.log_name, error)
        watched.silent_since = clock()
        return
    # After the other answer: a WLED that makes one refuses to make another.
    if clock() - watched.settings_asked_at >= ASK_SETTINGS_EVERY_S:
        watched.settings_asked_at = clock()
        watched.settings = await _settings(wled)


async def _settings(wled: WLEDDevice) -> WledSettings | None:
    try:
        return WledSettings.model_validate(await wled.wled.get_settings())
    except ValueError:
        # Without the error's text, which can quote what else is in them.
        _LOGGER.debug("WLED %s doesn't tell its settings", wled.log_name)
        return None


def _count(wled: WLEDDevice, now: float) -> _Count:
    output = wled.open_output
    if output is None:
        return _Count(now, None, 0)
    return _Count(now, ref(output), output.frames_on_the_wire)


def _sent_fps(before: _Count, now: _Count) -> float | None:
    """None when the output is another one."""
    if now.output is None or now.output != before.output:
        return None
    return (now.frames - before.frames) / (now.at - before.at)
