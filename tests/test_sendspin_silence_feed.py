"""While no Sendspin audio arrives, effects hear silence (#2249).

A microphone in a quiet room still delivers samples, so effects fade out.
A paused, stopped or reconnecting Sendspin stream delivered nothing, and
effects held their last frame. Once audio has reached LedFx, the stream
now hands LedFx silence, one sub-chunk per sub-chunk period, whenever no
audio has been delivered for two periods. Before the first audio there is
no frame to hold, and no measurement either: the silence scene keeps an
unreachable server's volume unknown.
"""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from tests.test_utilities.fake_sendspin import (
    PIECE,
    RATE,
    FakeServer,
    Heard,
    open_stream,
    wait_until,
)

PERIOD = PIECE / RATE


def test_silence_follows_once_audio_stops_and_not_before_there_was_any(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = FakeServer(monkeypatch)
    heard = Heard(server)
    sleeps: set[float] = set()
    sleep = asyncio.sleep

    async def note_and_sleep(seconds: float) -> None:
        sleeps.add(seconds)
        await sleep(seconds)

    monkeypatch.setattr("ledfx.sendspin.stream.asyncio.sleep", note_and_sleep)
    with open_stream(server, heard):
        time.sleep(5 * PERIOD)
        assert heard.silences == []

        before = time.monotonic()
        server.send(0.5, PIECE, server.clock_us)
        wait_until(lambda: len(heard.silences) >= 1)
        assert time.monotonic() - before > 2 * PERIOD
        assert len(heard.pieces) == 1

        wait_until(lambda: len(heard.silences) >= 11)
        # The first came after 2 periods, and the next ones one period apart.
        assert time.monotonic() - before > 11 * PERIOD
        sleeps.clear()
        wait_until(lambda: PERIOD in sleeps)  # so not much slower either
        assert heard.silences[0].dtype == np.float32

        # It goes on while the server is gone.
        server.is_silent = True
        server.tell("disconnect")
        there = len(heard.silences)
        wait_until(lambda: len(heard.silences) > there + 5)
