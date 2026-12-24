"""The Sendspin stream tells the audio service what it knows of playback.

It reported to the core's silence scene, found with getattr on the core;
it is now handed the audio service, which passes the reports to the
silence observer attached to it (#2200).
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from aiosendspin.models import PlayerCommand
from aiosendspin.models.core import ServerCommandPayload
from aiosendspin.models.player import PlayerCommandPayload

from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_sendspin import (
    FakeServer,
    new_stream,
    open_stream,
    wait_until,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


class ReportLog:
    """A silence observer that keeps every report."""

    def __init__(self) -> None:
        self.reports: list[tuple[str, str]] = []

    def report_volume(self, volume: float | None) -> None:
        self.reports.append(("volume", str(volume)))

    def report_source_silence(self, reason: str) -> None:
        self.reports.append(("silence", reason))

    def report_source_unknown(self, reason: str) -> None:
        self.reports.append(("unknown", reason))


CONNECTED = ("silence", "sendspin_connected")
STARTED = ("unknown", "sendspin_stream_started")


@pytest.fixture
def log() -> ReportLog:
    return ReportLog()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, log: ReportLog) -> Iterator[FakeServer]:
    """With a stream that is connected to it."""
    server = FakeServer(monkeypatch)
    with open_stream(server, silence_observer=log):
        yield server


def set_volume(server: FakeServer, volume: int) -> None:
    command = PlayerCommandPayload(PlayerCommand.VOLUME, volume=volume)
    server.tell("server_command", ServerCommandPayload(player=command))


def set_mute(server: FakeServer, mute: bool) -> None:
    command = PlayerCommandPayload(PlayerCommand.MUTE, mute=mute)
    server.tell("server_command", ServerCommandPayload(player=command))


def test_nothing_is_known_of_a_server_that_never_answered(
    monkeypatch: pytest.MonkeyPatch, log: ReportLog
) -> None:
    def refuse() -> None:
        raise ConnectionError("gone")

    server = FakeServer(monkeypatch)
    server.answer = refuse
    stream = new_stream(silence_observer=log)
    stream.start()
    wait_until(lambda: server.attempts == 2)
    stream.close()

    assert log.reports == []


def test_a_server_that_plays_nothing_is_silent(
    server: FakeServer, log: ReportLog
) -> None:
    set_mute(server, False)

    assert log.reports == [CONNECTED, ("silence", "sendspin_unmuted")]


def test_a_stream_hands_back_to_the_volume_until_it_ends(
    server: FakeServer, log: ReportLog
) -> None:
    server.start_stream()
    server.tell("stream_end", ["player"])
    server.start_stream()

    ended = ("silence", "sendspin_stream_ended")
    assert log.reports == [CONNECTED, STARTED, ended, STARTED]


def test_audio_without_the_start_of_a_stream_counts_too(
    server: FakeServer, log: ReportLog
) -> None:
    for _ in range(2):
        server.send(0.5, 100, server.clock_us)

    assert log.reports == [CONNECTED, ("unknown", "sendspin_audio_received")]


def test_a_paused_stream_reports_silence(server: FakeServer, log: ReportLog) -> None:
    server.start_stream()
    server.set_playback_speed(0)
    server.set_playback_speed(1000)

    assert log.reports[2:] == [
        ("silence", "sendspin_paused"),
        ("unknown", "sendspin_playback_resumed"),
    ]


def test_a_track_without_progress_is_not_paused(
    server: FakeServer, log: ReportLog
) -> None:
    """Each message holds all that is known of the track: what the one before
    said of the progress is over."""
    server.start_stream()
    for speed in (0, None, None):
        server.set_playback_speed(speed)

    assert log.reports[2:] == [
        ("silence", "sendspin_paused"),
        ("unknown", "sendspin_playback_resumed"),
    ]


def test_mute_and_volume_0_are_silent(server: FakeServer, log: ReportLog) -> None:
    server.start_stream()
    set_mute(server, True)
    set_volume(server, 0)
    set_mute(server, False)
    set_volume(server, 75)

    assert log.reports[2:] == [
        ("silence", "sendspin_muted"),
        ("silence", "sendspin_volume_changed"),
        ("silence", "sendspin_unmuted"),
        ("unknown", "sendspin_volume_changed"),
    ]


def test_a_command_without_a_volume_changes_nothing(
    server: FakeServer, log: ReportLog
) -> None:
    command = SimpleNamespace(command=PlayerCommand.VOLUME, volume=None)
    server.tell("server_command", SimpleNamespace(player=command))
    server.tell("server_command", ServerCommandPayload())

    assert log.reports == [CONNECTED]


def test_a_volume_that_a_server_sets_as_it_goes_is_no_error(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """LedFx can't report it any more."""

    async def refuse(**_state: object) -> None:
        raise RuntimeError("Client is not connected")

    monkeypatch.setattr(server, "send_player_state", refuse)
    caplog.set_level(logging.DEBUG, logger="ledfx")
    set_volume(server, 30)
    wait_until(lambda: "volume not reported" in caplog.text)

    assert all(record.levelno < logging.ERROR for record in caplog.records)


def test_a_server_that_goes_is_silent_until_it_plays_again(
    server: FakeServer, log: ReportLog
) -> None:
    server.start_stream()
    server.tell("disconnect")
    server.wait_until_connected()
    server.start_stream()

    gone = ("silence", "sendspin_disconnected")
    assert log.reports[2] == gone
    # The client tells of its own disconnect as well.
    assert [report for report in log.reports[3:] if report != gone] == [
        CONNECTED,
        STARTED,
    ]


def test_the_audio_service_passes_the_reports_to_its_observer() -> None:
    core = fake_ledfx()
    log = ReportLog()
    core.audio_service.attach_silence_observer(log)

    core.audio_service.report_source_silence("sendspin_paused")
    core.audio_service.report_source_unknown("sendspin_resumed")

    assert log.reports == [
        ("silence", "sendspin_paused"),
        ("unknown", "sendspin_resumed"),
    ]


def test_the_audio_service_drops_reports_with_no_observer() -> None:
    core = fake_ledfx()

    core.audio_service.report_source_silence("sendspin_paused")
    core.audio_service.report_source_unknown("sendspin_resumed")
