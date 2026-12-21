"""What ledfx.log and the console show of text that clients choose."""

import io
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest

from ledfx.__main__ import setup_logging

_LOGGER = logging.getLogger("ledfx.test_log_format")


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
    [in_file] = log.file.read_text(encoding="utf-8").splitlines()
    [on_console] = log.console.getvalue().splitlines()
    assert in_file.endswith(f"WARNING  Device {shown}: went away")
    assert on_console.endswith(f": Device {shown}: went away")


def test_a_traceback_keeps_its_lines(log: Log) -> None:
    try:
        raise ValueError("no such light: \ud83d")
    except ValueError:
        _LOGGER.exception("It failed")
    first, second, *_, last = log.file.read_text(encoding="utf-8").splitlines()
    assert first.endswith("ERROR    It failed")
    assert second == "Traceback (most recent call last):"
    assert last == r"ValueError: no such light: \ud83d"
