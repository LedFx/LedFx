"""Lines that clients write to the log: cleaned, bounded, and one a second."""

import logging
import time

import pytest

from ledfx.client_log import ClientLog, RateLimited
from ledfx.errors import Invalid


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time since the computer started, as its only item."""
    now = [0.5]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    return now


def test_a_line_is_cleaned_and_cut(
    clock: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    ClientLog().write("  caf\u00e9\nERROR forged" + "x" * 300, "10.0.0.7")

    [record] = caplog.records
    assert record.getMessage() == "Frontend log: cafERROR forged" + "x" * 185


def test_a_text_without_a_printable_character_is_refused(clock: list[float]) -> None:
    log = ClientLog()
    with pytest.raises(Invalid):
        log.write("\n\u00e9", "10.0.0.7")
    log.write("a line", "10.0.0.7")  # the refused one didn't count


def test_each_address_writes_one_line_a_second(clock: list[float]) -> None:
    log = ClientLog()
    log.write("one", "10.0.0.7")
    log.write("one", "10.0.0.8")
    clock[0] += 0.9
    with pytest.raises(RateLimited):
        log.write("two", "10.0.0.7")
    clock[0] += 0.1
    log.write("two", "10.0.0.7")


def test_an_address_can_write_after_the_clock_is_set_back(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = ClientLog()
    log.write("one", "10.0.0.7")
    an_hour_ago = time.time() - 3600
    monkeypatch.setattr("time.time", lambda: an_hour_ago)
    clock[0] += 1
    log.write("two", "10.0.0.7")
