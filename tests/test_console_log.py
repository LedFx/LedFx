"""A console that takes no text, as that of Windows while some of its text is selected,
holds up nothing in LedFx."""

import asyncio
import io
import logging
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx.configuration.fields import VirtualId
from ledfx.console_log import ConsoleHandler
from ledfx.effects.utils.logsec_helper import Teleplot
from tests.test_utilities.setup_log import logging_set_up, shown_on
from tests.test_utilities.virtuals_core import cfg, running_core

_LOGGER = logging.getLogger("ledfx.test_console_log")

LONGEST_WAIT = 20.0  # only a test that fails takes this long


class HeldConsole(io.StringIO):
    """It takes no text until it is let go."""

    def __init__(self) -> None:
        super().__init__()
        self.has_a_writer = threading.Event()
        self.let_go = threading.Event()

    @override
    def write(self, text: str, /) -> int:
        self.has_a_writer.set()
        self.let_go.wait()
        return super().write(text)


@pytest.fixture
def console() -> Iterator[HeldConsole]:
    held = HeldConsole()
    yield held
    held.let_go.set()


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(Teleplot, "send", MagicMock())
    yield from running_core(monkeypatch)


def ends(work: Callable[[], object]) -> bool:
    """Whether a thread gets to the end of work."""
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(LONGEST_WAIT)
    return not thread.is_alive()


def test_a_light_that_logs_its_frame_rate_is_drawn(
    ledfx: MagicMock, console: HeldConsole, tmp_path: Path
) -> None:
    light = VirtualId("matrix")
    ledfx.virtuals.set_effect(light, "single_color", cfg({"diag": True}), fallback=None)
    effect = ledfx.virtuals.get_or_raise(light).active_effect

    def draw_for_three_seconds() -> None:
        for _ in range(3):
            effect.logsec.lasttime -= 1
            effect._render()

    with logging_set_up(0, tmp_path, console):
        assert ends(draw_for_three_seconds)
        console.let_go.set()
        assert shown_on(console).count("ledfx.effects.utils.logsec_helper") == 3


def test_the_event_loop_goes_on(console: HeldConsole, tmp_path: Path) -> None:
    async def answer_two_pages() -> None:
        for page in range(2):
            _LOGGER.warning("page %s", page)
            await asyncio.sleep(0)

    with logging_set_up(0, tmp_path, console):
        assert ends(lambda: asyncio.run(answer_two_pages()))
        console.let_go.set()


def log_to(handler: ConsoleHandler, *lines: str) -> None:
    for line in lines:
        handler.handle(logging.makeLogRecord({"msg": line}))


def test_the_oldest_lines_are_left_out_and_counted(console: HeldConsole) -> None:
    handler = ConsoleHandler(console, most_lines=3)
    log_to(handler, "first")
    assert console.has_a_writer.wait(LONGEST_WAIT)
    log_to(handler, *"abcdefghij")
    console.let_go.set()
    handler.flush()
    log_to(handler, "last")
    handler.flush()
    handler.close()

    first, note, *others = console.getvalue().splitlines()
    assert first == "first"
    assert re.findall(r"\d+", note) == ["7"]
    assert others == ["h", "i", "j", "last"]


def test_a_line_that_the_console_refuses_does_not_end_it() -> None:
    class FailingOnce(io.StringIO):
        has_failed = False

        @override
        def write(self, text: str, /) -> int:
            if not self.has_failed:
                self.has_failed = True
                raise OSError("No console")
            return super().write(text)

    console = FailingOnce()
    handler = ConsoleHandler(console)
    log_to(handler, "refused", "taken")
    handler.flush()
    handler.close()
    assert console.getvalue() == "taken\n"


def a_process(folder: Path, lines: int, end: str = "") -> subprocess.Popen[str]:
    """It logs so many lines, and ends."""
    code = f"""
import logging, sys
from ledfx.__main__ import setup_logging

setup_logging(0, {str(folder)!r})
for number in range({lines}):
    logging.warning("line %s " + "." * 100, number)
{end}
"""
    return subprocess.Popen(
        [sys.executable, "-c", code], stderr=subprocess.PIPE, text=True
    )


def lines_in(text: str) -> list[int]:
    return [int(number) for number in re.findall(r"line (\d+) \.", text)]


@pytest.mark.parametrize(
    "end",
    ["", "sys.exit('It stopped')", "raise RuntimeError('It crashed')"],
    ids=["normal", "with a message", "crash"],
)
def test_the_console_has_every_line_when_ledfx_ends(tmp_path: Path, end: str) -> None:
    _, shown = a_process(tmp_path, 1000, end).communicate(timeout=60)
    assert lines_in(shown) == list(range(1000))
    for said in re.findall(r"'(.+)'", end):
        assert said in shown


def test_ledfx_ends_while_its_console_takes_nothing(tmp_path: Path) -> None:
    """Nobody reads the pipe, which is full after a part of the lines."""
    process = a_process(tmp_path, 2000)
    try:
        assert process.wait(timeout=60) == 0
    finally:
        process.kill()
        process.communicate()
    log = (tmp_path / "ledfx.log").read_text(encoding="utf-8")
    assert lines_in(log) == list(range(2000))
