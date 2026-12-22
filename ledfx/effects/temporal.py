import logging
import threading
import time

from pydantic import Field

from ledfx.configuration.fields import CoercedFloat
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect

_LOGGER = logging.getLogger(__name__)

# use 10 frames per second as default rate at 1x multiplier
# windows pre 3.11 will cap at 64Hz max for now,
# other OS at 100Hz with speed slider ot 10
DEFAULT_RATE = 1.0 / 10.0

# The end of each pause is a sleep, which a stop can't cut short: on Windows a
# wait on an event is only good to about 16 ms, and would slow a fast effect.
PRECISE_SLEEP = 0.02


@Effect.no_registration
class TemporalEffect(Effect):
    class Config(Effect.Config):
        speed: CoercedFloat = Field(
            1.0, description="Speed of the effect", ge=0.1, le=10
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self._stop_requested = threading.Event()
        self._thread: threading.Thread | None = None

    def thread_function(self):
        while not self._stop_requested.is_set():
            startTime = time.time()

            # Treat the return value of the effect loop as a speed modifier
            # such that effects that are naturally faster or slower can have
            # a consistent feel.
            sleepInterval = self.effect_loop()
            if sleepInterval is None:
                sleepInterval = 1.0
            sleepInterval = sleepInterval * DEFAULT_RATE

            # Calculate the time to sleep accounting for potential heavy
            # frame assembly operations
            timeToSleep = (sleepInterval / self.config.speed) - (
                time.time() - startTime
            )
            self._pause(max(timeToSleep, 0.001))

    def _pause(self, seconds: float) -> None:
        """Sleep, but no longer than PRECISE_SLEEP once a stop is requested."""
        end = time.perf_counter() + seconds
        if seconds > PRECISE_SLEEP and self._stop_requested.wait(
            seconds - PRECISE_SLEEP
        ):
            return
        time.sleep(max(0.0, end - time.perf_counter()))

    def effect_loop(self) -> float | None:
        """
        Triggered periodically based on the effect speed and
        any additional effect modifiers. Returns how many steps of the
        default rate to pause for, None for one.
        """

    @property
    def steps_passed(self) -> float:
        """One for each effect_loop: how often that runs is up to the speed, not
        to the frame rate of the light."""
        return 1.0

    def on_activate(self, pixel_count):
        self._stop_requested.clear()
        self._thread = threading.Thread(
            name=f"Effect: {self.name}", target=self.thread_function
        )
        self._thread.start()

    def deactivate(self):
        # The render thread stops an effect at the end of a transition, and the
        # loop stops one that is replaced: neither can wait out a slow effect's
        # pause.
        if self._thread is not None:
            self._stop_requested.set()
            self._thread.join()
            self._thread = None

        super().deactivate()
