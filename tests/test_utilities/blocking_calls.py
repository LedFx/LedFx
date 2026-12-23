"""Finds blocking calls that LedFx makes on an event loop's own thread."""

import asyncio
import sys
from collections.abc import Generator
from contextlib import contextmanager
from types import FrameType

# Python's audit events for work that waits for a disk, the network, another
# process or the clock. Work in an executor raises them on another thread.
BLOCKING_EVENTS = {
    "open",
    "os.listdir",
    "os.mkdir",
    "os.remove",
    "os.rename",
    "os.rmdir",
    "os.scandir",
    "shutil.copyfile",
    "shutil.move",
    "shutil.rmtree",
    "socket.connect",
    "socket.getaddrinfo",
    "subprocess.Popen",
    "time.sleep",
}

_watchers: list[list[str]] = []
_hook_installed = False


def _is_running_loop_thread() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _ledfx_caller(frame: FrameType | None) -> str | None:
    """The innermost LedFx frame, or None when LedFx made no part of the call
    or it is an import."""
    caller: str | None = None
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if module.startswith("importlib."):
            return None
        if caller is None and module.partition(".")[0] == "ledfx":
            caller = f"{module}.{frame.f_code.co_name}"
        frame = frame.f_back
    return caller


def _audit(event: str, args: tuple[object, ...]) -> None:
    if not _watchers or event not in BLOCKING_EVENTS or not _is_running_loop_thread():
        return
    caller = _ledfx_caller(sys._getframe(1))
    if caller is not None:
        for calls in _watchers:
            calls.append(f"{event} in {caller}")


@contextmanager
def blocking_calls_on_the_loop() -> Generator[list[str], None, None]:
    """Collect each blocking call LedFx makes on a running loop's thread, as
    "<event> in <module>.<function>". It sees no CPU work, such as decoding
    an image: only the file it was read from."""
    global _hook_installed
    if not _hook_installed:
        sys.addaudithook(_audit)  # there for the life of the process
        _hook_installed = True
    calls: list[str] = []
    _watchers.append(calls)
    try:
        yield calls
    finally:
        # By identity: another watcher's list may be equal to this one.
        _watchers[:] = [watcher for watcher in _watchers if watcher is not calls]
