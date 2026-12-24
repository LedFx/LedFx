"""What a start, a clear and the silence reports do to SendspinAudioStream."""

import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from tests.test_utilities.sendspin_messages import clear_of

if TYPE_CHECKING:
    from ledfx.sendspin.stream import SendspinAudioStream


@pytest.fixture()
def _skip_if_no_aiosendspin():
    pytest.importorskip("aiosendspin.client", exc_type=ImportError)


@pytest.fixture()
def stream(_skip_if_no_aiosendspin) -> "SendspinAudioStream":
    """Create a SendspinAudioStream with mocked SendspinClient."""
    from ledfx.sendspin.stream import SendspinAudioStream

    with patch("ledfx.sendspin.stream.SendspinClient", MagicMock()):
        s = SendspinAudioStream(
            config={
                "server_url": "ws://localhost:1234",
                "client_name": "LedFx",
            },
            callback=lambda *a: None,
            instance_id=str(uuid.uuid4()),
        )
    return s


class TestPartialAudio:
    """What waits to be played goes at a clear and at a start."""

    def test_buffers_cleared_on_stream_clear(self, stream: "SendspinAudioStream"):
        stream._leftover = np.ones(100, dtype=np.float32)
        stream._leftover_ts = 12345
        stream._chunk_buffer.append((0, 0, np.zeros(10, dtype=np.float32)))

        stream._stream_clear_handler(clear_of("player"))

        assert len(stream._leftover) == 0
        assert stream._leftover_ts == 0
        assert len(stream._chunk_buffer) == 0

    def test_partial_audio_cleared_on_stream_start(self, stream: "SendspinAudioStream"):
        stream._leftover = np.ones(25, dtype=np.float32)
        stream._leftover_ts = 12345

        msg = MagicMock()
        msg.payload.player = MagicMock()
        stream._stream_start_handler(msg)

        assert len(stream._leftover) == 0
        assert stream._leftover_ts == 0


class _SilenceSceneStub:
    def __init__(self, calls: list[tuple[str, str]]) -> None:
        self.calls = calls

    def report_source_silence(self, reason: str) -> None:
        self.calls.append(("silence", reason))

    def report_source_unknown(self, reason: str) -> None:
        self.calls.append(("unknown", reason))


class TestSendspinSilenceClassification:
    def test_missing_server_volume_preserves_previous_value_and_state(
        self, stream: "SendspinAudioStream"
    ):
        calls: list[tuple[str, str]] = []
        stream._silence_observer = _SilenceSceneStub(calls)
        stream._sendspin_volume = 75

        stream._handle_sendspin_volume(None)

        assert stream._sendspin_volume == 75
        assert calls == []

    def test_explicit_zero_server_volume_reports_silence(
        self, stream: "SendspinAudioStream"
    ):
        calls: list[tuple[str, str]] = []
        stream._silence_observer = _SilenceSceneStub(calls)
        stream._sendspin_volume = 75

        stream._handle_sendspin_volume(0)

        assert stream._sendspin_volume == 0
        assert calls == [("silence", "sendspin_volume_changed")]

    def test_stream_start_reports_unknown_until_volume_is_measured(
        self, stream: "SendspinAudioStream"
    ):
        calls: list[tuple[str, str]] = []
        controller = _SilenceSceneStub(calls)
        stream._silence_observer = controller
        stream._expecting_audio = True

        msg = MagicMock()
        msg.payload.player = MagicMock()
        stream._stream_start_handler(msg)

        assert calls == [("unknown", "sendspin_stream_started")]

    def test_pause_then_stream_resume_reports_silence_then_unknown(
        self, stream: "SendspinAudioStream"
    ):
        calls: list[tuple[str, str]] = []
        controller = _SilenceSceneStub(calls)
        stream._silence_observer = controller
        stream._expecting_audio = True

        stream._stream_end_handler(roles=None)
        msg = MagicMock()
        msg.payload.player = MagicMock()
        stream._stream_start_handler(msg)

        assert calls == [
            ("silence", "sendspin_stream_ended"),
            ("unknown", "sendspin_stream_started"),
        ]

    def test_idle_connection_and_unmute_without_stream_report_silence(
        self, stream: "SendspinAudioStream"
    ):
        calls: list[tuple[str, str]] = []
        controller = _SilenceSceneStub(calls)
        stream._silence_observer = controller
        stream._sendspin_disconnected = False
        stream._expecting_audio = False
        stream._report_sendspin_state("sendspin_connected")
        stream._sendspin_muted = False
        stream._report_sendspin_state("sendspin_unmuted")

        assert calls == [
            ("silence", "sendspin_connected"),
            ("silence", "sendspin_unmuted"),
        ]

    def test_explicit_pause_mute_zero_volume_and_disconnect_report_silence(
        self, stream: "SendspinAudioStream"
    ):
        calls: list[tuple[str, str]] = []
        controller = _SilenceSceneStub(calls)
        stream._silence_observer = controller
        stream._expecting_audio = True
        for attribute, value, reason in (
            ("_sendspin_paused", True, "paused"),
            ("_sendspin_paused", False, "unpaused"),
            ("_sendspin_muted", True, "muted"),
            ("_sendspin_muted", False, "unmuted"),
            ("_sendspin_volume", 0, "zero_volume"),
            ("_sendspin_disconnected", True, "disconnected"),
        ):
            setattr(stream, attribute, value)
            stream._report_sendspin_state(reason)

        stream._sendspin_disconnected = False
        stream._sendspin_volume = 100
        stream._sendspin_paused = False
        stream._report_sendspin_state("sendspin_playback_resumed")
        stream._sendspin_muted = False
        stream._report_sendspin_state("sendspin_unmuted")

        assert calls == [
            ("silence", "paused"),
            ("unknown", "unpaused"),
            ("silence", "muted"),
            ("unknown", "unmuted"),
            ("silence", "zero_volume"),
            ("silence", "disconnected"),
            ("unknown", "sendspin_playback_resumed"),
            ("unknown", "sendspin_unmuted"),
        ]
