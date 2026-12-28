"""A Condition whose wait ends on time on Windows too."""

import sys
import threading
import weakref

from typing_extensions import override

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    # From Windows' winbase.h and winnt.h.
    _HIGH_RESOLUTION = 0x2
    _ALL_ACCESS = 0x1F0003
    _FOREVER = 0xFFFFFFFF
    _FAILED = 0xFFFFFFFF
    _EVENT_ENDED_IT = 0

    _kernel32 = ctypes.WinDLL("kernel32")
    _kernel32.CreateWaitableTimerExW.restype = wintypes.HANDLE
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.SetWaitableTimer.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_longlong),
        wintypes.LONG,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
    )
    _kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
    _kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    _kernel32.ResetEvent.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    class TimedCondition(threading.Condition):
        """For one thread that waits, and holds the lock once: of two, the event and the
        timer would let only one go on, and the other might wait forever.

        A Condition ends at a tick of Windows' clock, up to 15.6 ms late. This one waits
        for a timer that is good to less than 1 ms and for an event, whichever comes
        first. Where Windows has no such timer (before Windows 10 1803), or refuses one,
        it waits as any Condition."""

        def __init__(self, lock: "threading.RLock | None" = None) -> None:
            super().__init__(lock)
            self._timer = _kernel32.CreateWaitableTimerExW(
                None, None, _HIGH_RESOLUTION, _ALL_ACCESS
            )
            self._was_told = False  # since the last wait began
            # Of the kind that is unset again by the wait that it ended.
            self._event = _kernel32.CreateEventW(None, False, False, None)
            for handle in (self._timer, self._event):
                if handle:
                    closing = weakref.finalize(self, _kernel32.CloseHandle, handle)
                    # A thread may still wait when LedFx ends, and Windows closes all.
                    closing.atexit = False

        @override
        def wait(self, timeout: float | None = None) -> bool:
            if timeout is None or not self._set_timer(timeout):
                return super().wait(timeout)
            # Nothing is lost between the caller's look and the wait: whoever
            # notifies holds the lock.
            _kernel32.ResetEvent(self._event)
            self._was_told = False
            both = (wintypes.HANDLE * 2)(self._event, self._timer)
            self.release()
            try:
                ended_by = _kernel32.WaitForMultipleObjects(2, both, False, _FOREVER)
            finally:
                self.acquire()
            if ended_by == _FAILED:
                return self._was_told or super().wait(timeout)
            return ended_by == _EVENT_ENDED_IT

        def _set_timer(self, seconds: float) -> bool:
            """Whether it will tell when so many seconds are over."""
            if not self._timer or not self._event:
                return False
            # In 100 ns; below zero means from now on.
            due = ctypes.c_longlong(-max(0, round(seconds * 1e7)))
            return bool(
                _kernel32.SetWaitableTimer(
                    self._timer, ctypes.byref(due), 0, None, None, False
                )
            )

        @override
        def notify(self, n: int = 1) -> None:
            super().notify(n)
            self._was_told = True
            if self._event:
                _kernel32.SetEvent(self._event)

else:
    TimedCondition = threading.Condition
