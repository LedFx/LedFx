"""The Sendspin stream tells the audio service what it knows of playback.

It reported to the core's silence scene, found with getattr on the core;
it is now handed the audio service, which passes the reports to the
silence observer attached to it (#2200).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.test_utilities.fake_ledfx import fake_ledfx

if TYPE_CHECKING:
    from ledfx.sendspin.stream import SendspinAudioStream

pytest.importorskip("aiosendspin")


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


def make_stream(observer: ReportLog) -> SendspinAudioStream:
    from ledfx.sendspin.stream import SendspinAudioStream

    return SendspinAudioStream(
        config={"server_url": "ws://localhost:1234"},
        callback=print,
        instance_id="test-instance",
        silence_observer=observer,
    )


def test_a_paused_stream_reports_silence() -> None:
    log = ReportLog()
    stream = make_stream(log)
    stream._expecting_audio = True
    stream._sendspin_paused = True

    stream._report_sendspin_state("sendspin_paused")

    assert log.reports == [("silence", "sendspin_paused")]


def test_a_playing_stream_hands_back_to_the_volume() -> None:
    log = ReportLog()
    stream = make_stream(log)
    stream._expecting_audio = True

    stream._report_sendspin_state("sendspin_resumed")

    assert log.reports == [("unknown", "sendspin_resumed")]


def test_a_track_without_progress_is_not_paused() -> None:
    """Each message holds all that is known of the track: what the one before
    said of the progress is over."""
    from aiosendspin.models.core import ServerStatePayload
    from aiosendspin.models.metadata import MetadataStatePayload, Progress

    log = ReportLog()
    stream = make_stream(log)
    stream._expecting_audio = True
    paused = Progress(track_progress=0, track_duration=1000, playback_speed=0)
    for progress in (paused, None, None):
        metadata = MetadataStatePayload(timestamp=1, progress=progress)
        stream._metadata_pause_handler(ServerStatePayload(metadata=metadata))

    assert log.reports == [
        ("silence", "sendspin_paused"),
        ("unknown", "sendspin_playback_resumed"),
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
