"""Tests for the Web Audio handlers (audio_stream_data and audio_stream_data_v2)."""

import base64
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from ledfx.api import websocket
from ledfx.api.websocket import WebAudioStream, websocket_handlers


@pytest.mark.parametrize(
    "payload",
    [
        [0.5, -0.25, 1.0],  # current frontend: Array.from(Float32Array)
        {"0": 0.5, "1": -0.25, "2": 1.0},  # older frontends: raw Float32Array
    ],
)
def test_audio_stream_data_accepts_list_and_dict(payload: object) -> None:
    callback = MagicMock()
    stream = WebAudioStream("client-1", callback)
    stream.start()
    message = {"type": "audio_stream_data", "client": "client-1", "data": payload}

    with patch.object(websocket, "ACTIVE_AUDIO_STREAM", stream):
        websocket_handlers["audio_stream_data"](MagicMock(), message)

    np.testing.assert_array_equal(
        callback.call_args.args[0],
        np.array([0.5, -0.25, 1.0], dtype=np.float32),
    )


@pytest.mark.parametrize(
    "payload",
    [None, 3, "123", "", ["a", "b"], ["0.25", "0.5"], [[1.0], [2.0]], [10**400]],
)
def test_audio_stream_data_rejects_malformed_payload(payload: object) -> None:
    callback = MagicMock()
    stream = WebAudioStream("client-1", callback)
    stream.start()
    message = {"type": "audio_stream_data", "client": "client-1", "data": payload}

    with patch.object(websocket, "ACTIVE_AUDIO_STREAM", stream):
        # Must not raise: an exception here ends the websocket receive loop
        websocket_handlers["audio_stream_data"](MagicMock(), message)

    callback.assert_not_called()


def test_audio_stream_data_reads_back_what_was_set() -> None:
    stream = WebAudioStream("client-1", MagicMock())
    samples = np.array([0.5, -0.25], dtype=np.float32)

    stream.data = samples

    assert stream.data is samples


def _send_v2(pcm: bytes) -> MagicMock:
    callback = MagicMock()
    stream = WebAudioStream("client-1", callback)
    stream.start()
    message = {
        "type": "audio_stream_data_v2",
        "client": "client-1",
        "data": base64.b64encode(pcm).decode(),
    }
    with patch.object(websocket, "ACTIVE_AUDIO_STREAM", stream):
        websocket_handlers["audio_stream_data_v2"](MagicMock(), message)
    return callback


def test_audio_stream_data_v2_scales_every_16_bit_value() -> None:
    # Every int16 value, each scaled as before: 0 and up over 32767,
    # negatives over 32768, so the ends land on exactly 1 and -1.
    values = np.arange(-32768, 32768, dtype="<i2")
    expected = np.array(
        [v / 32767 if v >= 0 else v / 32768 for v in values.tolist()],
        dtype=np.float32,
    )

    callback = _send_v2(values.tobytes())

    samples = callback.call_args.args[0]
    assert samples.dtype == np.float32
    np.testing.assert_array_equal(samples, expected)
    assert samples[0] == -1.0
    assert samples[-1] == 1.0


def test_audio_stream_data_v2_drops_a_frame_of_odd_length() -> None:
    # Must not raise: an exception here ends the websocket receive loop
    callback = _send_v2(b"\x01\x00\x02")

    callback.assert_not_called()
