"""The recording that somebody starts, so that they can make a problem happen, and stops
for the support package. There is one at most, for all pages."""

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated

from aiohttp import web

from ledfx.api.v2.core.binding import Depends
from ledfx.api.v2.models.system import ProblemRecording
from ledfx.api.v2.recording import Recorder
from ledfx.errors import Conflict
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

LONGEST_S = 600.0
# For whoever comes back late, or saves it on another computer.
KEPT_FOR_S = 3600.0


class ProblemRecorder:
    """Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self.recorder: Recorder | None = None
        self.is_running = False
        self._ended_by_itself = False
        self._next: asyncio.TimerHandle | None = None

    def shown(self) -> ProblemRecording:
        recorder = self.recorder
        if recorder is None:
            return ProblemRecording(
                state="none",
                started_at=None,
                duration_s=0,
                longest_s=LONGEST_S,
                ended_by_itself=False,
            )
        return ProblemRecording(
            state="running" if self.is_running else "stopped",
            started_at=recorder.began_at,
            duration_s=recorder.seconds,
            longest_s=LONGEST_S,
            ended_by_itself=self._ended_by_itself,
        )

    def start(self) -> None:
        """Start one in place of the last one. One that runs goes on."""
        if self.is_running:
            return
        self.recorder = Recorder(self._ledfx)
        self.is_running, self._ended_by_itself = True, False
        self._then(LONGEST_S, self._end_by_itself)
        self._tell()

    def stop(self) -> None:
        """Stop it, and keep what it has. Raises Conflict if there is none."""
        if self.recorder is None:
            raise Conflict(Message("no_problem_recording", "LedFx isn't recording."))
        if not self.is_running:
            return
        self.recorder.stop()
        self.is_running = False
        self._then(KEPT_FOR_S, self.remove)
        self._tell()

    def remove(self) -> None:
        """Throw it away, also while it runs."""
        if self.recorder is None:
            return
        self.recorder.stop()
        self.recorder, self.is_running = None, False
        if self._next is not None:
            self._next.cancel()
        self._tell()

    def _end_by_itself(self) -> None:
        self._ended_by_itself = True
        self.stop()

    def _then(self, seconds: float, do: Callable[[], None]) -> None:
        if self._next is not None:
            self._next.cancel()
        self._next = asyncio.get_running_loop().call_later(seconds, do)

    def _tell(self) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.PROBLEM_RECORDING, None)
        )


_KEY: web.AppKey[ProblemRecorder] = web.AppKey("v2_problem_recorder")


def _get_problem_recorder(request: web.Request) -> ProblemRecorder:
    return request.app[_KEY]


ProblemRecorderDep = Annotated[ProblemRecorder, Depends(_get_problem_recorder)]


def add_problem_recorder(app: web.Application, ledfx: "LedFxCore") -> None:
    """Give app the one it has. What runs ends when LedFx does."""
    recorder = app[_KEY] = ProblemRecorder(ledfx)

    async def throw_away(_app: web.Application) -> None:
        recorder.remove()

    app.on_shutdown.append(throw_away)
