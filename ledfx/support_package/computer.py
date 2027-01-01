"""The computer that LedFx runs on: its processor, and how busy that is."""

import re
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping
from contextlib import suppress
from functools import cache
from pathlib import Path
from typing import NamedTuple

from ledfx.crash_reports import what_a_thread_does
from ledfx.drawing import EndedThread
from ledfx.support_package.cleaning import LEFT_OUT

# What the makers of processors call them. Somebody who sets up a virtual computer can
# give its processor any name, so only these words of it are shown, and its numbers.
_WORDS = frozenset(
    [
        "ai",
        "amd",
        "apple",
        "arm",
        "athlon",
        "atom",
        "celeron",
        "common",
        "compute",
        "cooper",
        "core",
        "cortex",
        "cpu",
        "duo",
        "elite",
        "epyc",
        "extreme",
        "fx",
        "gen",
        "gold",
        "graphics",
        "hs",
        "hx",
        "intel",
        "kvm",
        "m",
        "max",
        "microsoft",
        "mobile",
        "model",
        "module",
        "oryon",
        "pentium",
        "pi",
        "plus",
        "processor",
        "pro",
        "qemu",
        "qualcomm",
        "quad",
        "radeon",
        "raspberry",
        "rev",
        "ryzen",
        "silver",
        "snapdragon",
        "threadripper",
        "ultra",
        "version",
        "virtual",
        "w",
        "w/",
        "with",
        "x",
        "xeon",
        "z1",
        "zero",
        "platinum",
        "bronze",
        "b",
        "@",
        "-",
    ]
)
_MAKERS = frozenset(
    [
        "amd",
        "apple",
        "arm",
        "cortex",
        "intel",
        "kvm",
        "qemu",
        "qualcomm",
        "raspberry",
        "snapdragon",
    ]
)
_NUMBER = re.compile(
    r"\d{1,4}\+?|\d+\.\d+(ghz|mhz|\+)?|\d+(ghz|mhz)|\d+(st|nd|rd|th)|\d+-core|v\d|m\d"
    r"|cortex-[amx]\d+|\d[a-z]\d{2}[a-z]?|\d{4}[a-z]{1,2}-[a-z]"
    r"|i\d-n\d{3}|x\d-z\d{4}|a\d{1,2}-\d{4}[a-z]?|(two|quad|six|eight)-core|max\+|(i\d|e\d|d|w|n|j|g|x|x\d[ep])?-?\d{2,6}[a-z]{0,2}\d?d?",
    re.IGNORECASE,
)
_MARKS = re.compile(r"\((r|tm|c)\)|[®™©]", re.IGNORECASE)


@cache
def processor() -> str:
    """The name of the processor, as far as it has known words. It can ask another
    program."""
    try:
        name = _name_from_the_system()
    except (OSError, subprocess.SubprocessError):
        return LEFT_OUT
    return cleaned_name(name)


def cleaned_name(name: str) -> str:
    words = _MARKS.sub(" ", name).split()
    if not any(re.split(r"\W", word.casefold())[0] in _MAKERS for word in words):
        return LEFT_OUT
    shown = [
        word
        if word.casefold() in _WORDS or _NUMBER.fullmatch(word) is not None
        else LEFT_OUT
        for word in words
    ]
    return " ".join(shown)


def _name_from_the_system() -> str:
    if sys.platform == "win32":
        import winreg

        path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0])
    if sys.platform == "darwin":
        asked = ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]
        done = subprocess.run(
            asked, capture_output=True, text=True, timeout=5, check=True
        )
        return done.stdout
    # A Raspberry Pi and its like say there what they are.
    board = Path("/proc/device-tree/model")
    if board.is_file():
        return board.read_text(encoding="utf-8", errors="replace").strip("\0")
    info = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    found = re.search(r"^model name\s*:(.*)$", info, re.MULTILINE)
    return "" if found is None else found[1]


# ---- how busy it is ----


class Used(NamedTuple):
    """The processor time that was used until a moment, in seconds."""

    at: float
    by_ledfx: float
    # Of all processors together, by every program, and how much there was; None if the
    # system doesn't tell.
    by_all: float | None
    there_was: float | None
    # Of each of LedFx's threads, by the number that the system has for it.
    by_thread: Mapping[int, float]
    # What each does, for those that Python knows.
    threads: Mapping[int, str]


class Load(NamedTuple):
    """How busy the computer was between two moments."""

    processors_for_ledfx: float  # 1.0 is all the time of one
    all_percent: float | None  # of all processors together, by every program
    # What each kind of LedFx's threads used, in percent of one processor.
    threads: Mapping[str, float]


def used_until_now(*, each_thread: bool) -> Used:
    """It asks the system: not on the loop. Asking for each thread takes some 10 ms on
    Windows, and no light is drawn meanwhile."""
    by_all = there_was = None
    by_thread: dict[int, float] = {}
    with suppress(Exception):  # only nice to know
        import psutil  # as in __main__, LedFx runs without it

        times = psutil.cpu_times()
        guest = getattr(times, "guest", 0.0) + getattr(times, "guest_nice", 0.0)
        there_was = sum(times) - guest  # Linux counts that time twice
        by_all = there_was - times.idle - getattr(times, "iowait", 0.0)
        if (
            each_thread and sys.platform != "darwin"
        ):  # it numbers them in another way than Python
            by_thread = {
                one.id: one.user_time + one.system_time
                for one in psutil.Process().threads()
            }
    threads = {
        one.native_id: what_a_thread_does(one.name)
        for one in threading.enumerate()
        if one.native_id is not None
    }
    return Used(
        time.perf_counter(), time.process_time(), by_all, there_was, by_thread, threads
    )


def load_between(before: Used, after: Used, ended: Iterable[EndedThread] = ()) -> Load:
    """ended: threads that ended between them, which the system doesn't know any more."""
    seconds = max(after.at - before.at, 1e-3)
    all_percent = None
    if (
        before.by_all is not None
        and before.there_was is not None
        and after.by_all is not None
        and after.there_was is not None
        and after.there_was > before.there_was
    ):
        by_all = after.by_all - before.by_all
        all_percent = 100 * by_all / (after.there_was - before.there_was)
    does = {**before.threads, **after.threads}
    worked: defaultdict[str, float] = defaultdict(float)
    # The system can give the number of an ended thread to a new one: what it had at the
    # beginning is the first one's.
    at_first = dict(before.by_thread)
    if after.by_thread:  # else the system doesn't tell of the others
        for number, name, used in ended:
            worked[what_a_thread_does(name)] += used - at_first.pop(number, 0.0)
    for number, used in after.by_thread.items():
        worked[does.get(number, "other")] += used - at_first.pop(number, 0.0)
    threads = {name: max(100 * used / seconds, 0.0) for name, used in worked.items()}
    return Load((after.by_ledfx - before.by_ledfx) / seconds, all_percent, threads)
