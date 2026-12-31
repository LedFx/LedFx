"""What ledfx.log and the console show of text that clients choose."""

import io
import logging
import re
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest

from ledfx.__main__ import setup_logging

_LOGGER = logging.getLogger("ledfx.test_log_format")

# Where a record starts, in the file and on the console. The lines after it,
# up to the next record, are its own: those of a traceback.
_RECORD_START = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} |\[[A-Z]+ *\] ")


class Log(NamedTuple):
    file: Path
    console: io.StringIO


@pytest.fixture
def log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Log]:
    """The log as LedFx sets it up at the start."""
    console = io.StringIO()
    monkeypatch.setattr(sys, "stderr", console)
    root = logging.getLogger()
    # setup_logging changes the level of these, and adds its handlers.
    quiet = ("aiohttp.access", "zeroconf", "lifx", "PIL", "urllib3")
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    loggers = [root, *map(logging.getLogger, quiet)]
    levels = [logger.level for logger in loggers]
    handlers = list(root.handlers)
    setup_logging(logging.INFO, str(tmp_path))
    yield Log(tmp_path / "ledfx.log", console)
    for handler in set(root.handlers) - set(handlers):
        root.removeHandler(handler)
        if isinstance(handler, logging.FileHandler):
            handler.close()
    for logger, level in zip(loggers, levels, strict=True):
        logger.setLevel(level)


def own_lines(text: str) -> list[str]:
    """The lines of this file's records. Other loggers write in between: an
    effect that an earlier test left running logs when it is collected."""
    lines: list[str] = []
    is_own = False
    for line in text.splitlines():
        if _RECORD_START.match(line):
            is_own = f" {_LOGGER.name} " in line
        if is_own:
            lines.append(line)
    return lines


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Bar\nForged", r"Bar\nForged"),
        ("Bar\r\x1b[2J\x85", r"Bar\r\x1b[2J\x85"),
        ("Bar\u2028Two\u2029", r"Bar\u2028Two\u2029"),
        ("Party \ud83d", r"Party \ud83d"),
        ("Küche 🎉 灯", "Küche 🎉 灯"),
    ],
    ids=["line break", "control", "separator", "half an emoji", "letters"],
)
def test_a_message_is_one_line(log: Log, name: str, shown: str) -> None:
    _LOGGER.warning("Device %s: went away", name)
    [in_file] = own_lines(log.file.read_text(encoding="utf-8"))
    [on_console] = own_lines(log.console.getvalue())
    assert in_file.endswith(f"WARNING  Device {shown}: went away")
    assert on_console.endswith(f": Device {shown}: went away")


def test_a_traceback_keeps_its_lines(log: Log) -> None:
    try:
        raise ValueError("no such light: \ud83d")
    except ValueError:
        _LOGGER.exception("It failed")
    first, second, *_, last = own_lines(log.file.read_text(encoding="utf-8"))
    assert first.endswith("ERROR    It failed")
    assert second == "Traceback (most recent call last):"
    assert last == r"ValueError: no such light: \ud83d"


@pytest.mark.parametrize(
    ("error", "logged"),
    [(RuntimeError("boom"), 1), (SystemExit(1), 0)],
    ids=["an error", "a thread that ends itself"],
)
def test_the_log_says_which_thread_ended_with_an_error(
    log: Log, error: BaseException, logged: int
) -> None:
    """LedFx on Windows has no console to show it on."""

    def end() -> None:
        raise error

    thread = threading.Thread(target=end, name="Sender: Kitchen")
    thread.start()
    thread.join()
    text = log.file.read_text(encoding="utf-8")
    named = [line for line in text.splitlines() if "Sender: Kitchen" in line]
    assert [" ERROR " in line for line in named] == [True] * logged
    assert text.count("RuntimeError: boom") == logged
