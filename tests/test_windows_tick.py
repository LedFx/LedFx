"""The clock tick by which Windows wakes LedFx's threads."""

import ctypes
import sys
from unittest.mock import MagicMock

import pytest

from ledfx import windows_tick
from ledfx.windows_tick import short_tick

if sys.platform != "win32":
    pytest.skip("only Windows has it", allow_module_level=True)


def tick_ms() -> float:
    """The tick that this process has now."""
    longest, shortest, now = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
    if sys.platform == "win32":
        ctypes.WinDLL("ntdll").NtQueryTimerResolution(
            ctypes.byref(longest), ctypes.byref(shortest), ctypes.byref(now)
        )
    return now.value / 10_000  # it counts in 100 ns


def test_the_tick_is_short_until_the_last_one_lets_go() -> None:
    before = tick_ms()
    with short_tick():
        with short_tick():
            assert tick_ms() <= 1
        assert tick_ms() <= 1
    assert tick_ms() == before


def test_an_error_gives_the_short_tick_back() -> None:
    before = tick_ms()
    with pytest.raises(RuntimeError), short_tick():
        raise RuntimeError("a bug")
    assert tick_ms() == before


def test_all_goes_on_if_windows_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """What it didn't give isn't given back."""
    winmm = MagicMock()
    winmm.timeBeginPeriod.return_value = 97  # TIMERR_NOCANDO
    monkeypatch.setattr(windows_tick, "_winmm", winmm)
    ran = False

    with short_tick():
        ran = True

    assert ran
    winmm.timeEndPeriod.assert_not_called()
