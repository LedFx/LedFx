import threading
import timeit
from abc import ABC, abstractmethod
from copy import copy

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


class FlashTimes:
    """When a flash comes up, is held and fades out. All of its lights go by the same
    one, so it is over on all of them at once. The drawing thread reads it while the
    event loop changes it."""

    def __init__(self, ramp: float, hold: float, fade: float) -> None:
        """In ms, from now."""
        self._lock = threading.Lock()
        self._is_over = False
        self._start = timeit.default_timer()
        self._ramp = ramp / 1000.0
        self._fade = fade / 1000.0
        self._hold_end = self._ramp + hold / 1000.0

    def weight(self) -> float | None:
        """How much the flash covers now, from 0 to 1. None once it is over."""
        with self._lock:
            return self._weight_after(timeit.default_timer() - self._start)

    def hold_from_now(self, hold: float) -> bool:
        """Show it in full for hold ms from now, then fade it out, also while it
        fades out already. Its ramp still goes to the end. False if it is over."""
        with self._lock:
            passed = timeit.default_timer() - self._start
            if self._weight_after(passed) is None:
                return False
            self._hold_end = max(self._ramp, passed + hold / 1000.0)
            return True

    def ends_in(self) -> float:
        """How many seconds are left, with the fade."""
        with self._lock:
            passed = timeit.default_timer() - self._start
            return max(0.0, self._hold_end + self._fade - passed)

    def end(self) -> None:
        """At once, without the fade."""
        with self._lock:
            self._is_over = True

    def _weight_after(self, passed: float) -> float | None:
        self._is_over = self._is_over or passed > self._hold_end + self._fade
        if self._is_over:
            return None
        if passed < self._ramp:
            return passed / self._ramp
        if passed <= self._hold_end:
            return 1.0
        return (self._hold_end + self._fade - passed) / self._fade


class Flash(Oneshot):
    """A colour over all pixels of one light."""

    def __init__(self, color, ramp, hold, fade, brightness):
        """
        Force all pixels in virtual to color over a time envelope defined in ms.

        Parameters:
            color of the flash
            ramp time from in ms
            hold time in ms
            fade time in ms
            brightness of the flash
        """
        super().__init__()
        self._color = np.array(color, dtype=float) * brightness
        self._weight = 0.0
        self.times = FlashTimes(ramp, hold, fade)

    def for_another_light(self) -> "Flash":
        """The same flash, with the same times. It can be ended by itself."""
        return copy(self)

    def init(self):
        return

    def update(self):
        weight = self.times.weight()
        if weight is None:
            self._active = False
        self._weight = weight or 0.0

    def apply(self, seg, start, stop):
        weight = self._weight  # once, as another thread may change it
        blend = np.multiply(self._color, weight)
        np.multiply(seg, 1 - weight, seg)
        np.add(seg, blend, seg)
