"""Windows' clock tick, by which a thread waits for Python's interpreter lock."""

import contextlib
import sys
from collections.abc import Generator

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _TICK_MS = 1
    _TIMERR_NOERROR = 0  # from Windows' timeapi.h
    # From Windows' processthreadsapi.h.
    _PROCESS_POWER_THROTTLING = 4
    _POWER_THROTTLING_VERSION = 1
    _IGNORE_TIMER_RESOLUTION = 0x4

    class _PowerThrottling(ctypes.Structure):
        _fields_ = (
            ("version", wintypes.ULONG),
            ("we_decide_on", wintypes.ULONG),
            ("switched_on", wintypes.ULONG),
        )

    _winmm = ctypes.WinDLL("winmm")
    _kernel32 = ctypes.WinDLL("kernel32")
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.SetProcessInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )

    def _keep_the_tick_while_hidden() -> None:
        """Windows 11 goes back to the long tick for a program whose windows
        nobody sees, unless it asks not to. Windows 10 doesn't, and refuses this."""
        asked = _PowerThrottling(
            version=_POWER_THROTTLING_VERSION,
            we_decide_on=_IGNORE_TIMER_RESOLUTION,
            switched_on=0,
        )
        _kernel32.SetProcessInformation(
            _kernel32.GetCurrentProcess(),
            _PROCESS_POWER_THROTTLING,
            ctypes.byref(asked),
            ctypes.sizeof(asked),
        )

    @contextlib.contextmanager
    def short_tick() -> Generator[None]:
        """Have Windows tick every ms, not every 15.6 ms, for this process.

        A thread that waits for the interpreter lock asks for it after
        sys.getswitchinterval(), which Windows rounds up to its next tick. Several
        can ask at the same time: Windows counts them. If it refuses, all goes on
        with the long tick."""
        _keep_the_tick_while_hidden()
        is_short = _winmm.timeBeginPeriod(_TICK_MS) == _TIMERR_NOERROR
        try:
            yield
        finally:
            if is_short:
                _winmm.timeEndPeriod(_TICK_MS)

else:

    @contextlib.contextmanager
    def short_tick() -> Generator[None]:
        """Other systems wait as long as they are told."""
        yield
