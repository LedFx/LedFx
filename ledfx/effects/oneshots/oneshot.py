import threading
import timeit
from abc import ABC, abstractmethod

import numpy as np


class Oneshot(ABC):
    """
    Base class for all oneshot types.

    Oneshot is an effect that is triggered manually (through, for example, REST API).
    """

    def __init__(self):
        self._active: bool = True
        self._pixel_count: int = 0

    @abstractmethod
    def init(self):
        raise NotImplementedError("Please implement this method")

    @abstractmethod
    def update(self):
        raise NotImplementedError("Please implement this method")

    @abstractmethod
    def apply(self, seg, start, stop):
        raise NotImplementedError("Please implement this method")

    @property
    def active(self):
        return self._active

    @active.setter
    def active(self, active):
        self._active = active

    @property
    def pixel_count(self):
        return self._pixel_count

    @pixel_count.setter
    def pixel_count(self, pixel_count):
        self._pixel_count = pixel_count


class Flash(Oneshot):
    def __init__(self, color, ramp, hold, fade, brightness):
        """
        Force all pixels in virtual to color over a time envelope defined in ms.

        Parameters:
            color of the flash
            ramp time from in ms
            hold time in ms
            fade time in ms
            brightness of the flash
        Returns:
            True if oneshot was activated, False if not
        """
        super().__init__()
        self._color = np.array(color, dtype=float) * brightness
        self._ramp = ramp / 1000.0
        self._hold = hold / 1000.0
        self._fade = fade / 1000.0
        self._start = timeit.default_timer()
        self._hold_end = self._ramp + self._hold
        self._fade_end = self._ramp + self._hold + self._fade
        self._weight = 0.0
        # The drawing thread moves it on, the event loop prolongs it.
        self._lock = threading.Lock()

    def init(self):
        return

    def update(self):
        with self._lock:
            self._move_on()

    @property
    def ends_in(self) -> float:
        """How many seconds it still runs, the fade included."""
        return max(0.0, self._start + self._fade_end - timeit.default_timer())

    def hold_from_now(self, hold: float) -> bool:
        """Show it in full for hold ms from now, then fade it out, also while it
        fades out already. Its ramp still goes to the end. False if it has ended."""
        with self._lock:
            self._move_on()
            if not self._active:
                return False
            passed = timeit.default_timer() - self._start
            self._hold_end = max(self._ramp, passed + hold / 1000.0)
            self._fade_end = self._hold_end + self._fade
            return True

    def end(self) -> None:
        """At once, without its fade."""
        with self._lock:
            self._active = False

    def _move_on(self) -> None:
        """Bring it to now. Call with the lock held."""
        passed = timeit.default_timer() - self._start
        if passed < self._ramp:
            self._weight = passed / self._ramp
        elif passed <= self._hold_end:
            self._weight = 1.0
        elif passed <= self._fade_end:
            self._weight = (self._fade_end - passed) / self._fade
        else:
            self._active = False
            self._weight = 0.0

    def apply(self, seg, start, stop):
        weight = self._weight  # once, as another thread may change it
        blend = np.multiply(self._color, weight)
        np.multiply(seg, 1 - weight, seg)
        np.add(seg, blend, seg)
