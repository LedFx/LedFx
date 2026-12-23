"""subscribe_signals over the websocket."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import get_args
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.drafts import DraftSound
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.sources import SourceName
from ledfx.signals import SignalWatchers
from ledfx.spectrum import Spectrum
from tests.api_v2.live_client import Json, LiveClient, greeted
from tests.api_v2.virtuals_client import IDS, Client
from tests.test_utilities.virtuals_core import running_core

REAL = Signals(
    {"bass": 0.123456, "beat": 0.5}, {"kick": 7, "hat": 2}, np.zeros(0, np.float32)
)


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        core.loop = asyncio.get_running_loop()
        core.spectrum = Spectrum(core)
        core.signals = SignalWatchers(core)
        yield core
        for draft in core.drafts.all():
            core.drafts.end(draft.id)


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect("/api/v2/websocket"))
    yield client
    await client.socket.close()


def _play(core: MagicMock) -> None:
    for watcher in core.signals._watchers:
        watcher.on_signals(REAL)


async def _expect_silence(live: LiveClient) -> None:
    """After what was on its way, nothing comes for a while."""
    await live.send("nonsense", 1)
    while (await live.receive())["type"] != "error":
        pass
    await asyncio.sleep(0.05)
    with contextlib.suppress(TimeoutError):
        await live.socket.receive(timeout=0.001)
    await asyncio.sleep(0.1)
    await live.expect_nothing_more()


async def _draft(core: MagicMock, sound: DraftSound) -> str:
    description = read_description({"version": 1, "nodes": [], "output": None})
    draft = await core.drafts.create(description, duration_s=60, sound=sound)
    return draft.id


async def test_it_has_the_sources_that_were_asked_for(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    answer = await live.ask("subscribe_signals", 7, sources=["bass", "kick"], fps=20)
    assert answer == {"type": "ok", "id": 7, "fps": 20}
    _play(v2_ledfx)
    assert await live.receive() == {
        "type": "sound_signals",
        "id": 7,
        "levels": {"bass": 0.1235},
        "hits": {"kick": 7},
    }
    [watcher] = v2_ledfx.signals._watchers
    assert watcher.sources == {"bass", "kick"}


async def test_without_sources_it_has_all(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_signals", 7)
    [watcher] = v2_ledfx.signals._watchers
    assert watcher.sources == set(get_args(SourceName))


@pytest.mark.parametrize("of_a_draft", [False, True])
async def test_it_says_and_keeps_to_how_often_the_sound_is_read(
    live: LiveClient, v2_ledfx: MagicMock, of_a_draft: bool
) -> None:
    fields: Json = {}
    if of_a_draft:
        fields["draft_id"] = await _draft(v2_ledfx, DraftSound.LIVE)
    answer = await live.ask("subscribe_signals", 7, fps=120, **fields)
    assert answer["fps"] == v2_ledfx.config.audio.sample_rate == 60
    [watcher] = v2_ledfx.signals._watchers
    assert watcher.interval_s == pytest.approx(1 / 60)


@pytest.mark.parametrize(
    "fields", [{"sources": []}, {"sources": ["treble"]}, {"draft_id": "drf_0000000000"}]
)
async def test_what_does_not_fit_is_refused(live: LiveClient, fields: Json) -> None:
    assert (await live.ask("subscribe_signals", 7, **fields))["type"] == "error"


async def test_a_draft_with_the_test_sound(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    draft_id = await _draft(v2_ledfx, DraftSound.TEST)
    await live.ask("subscribe_signals", 7, draft_id=draft_id, fps=60)
    _play(v2_ledfx)  # which the draft doesn't hear
    for _ in range(3):
        message = await live.receive()
        assert isinstance(message["levels"], dict)
        assert set(message["levels"]) > {"bass", "pitch"}

    await v2_ledfx.drafts.change(draft_id, sound=DraftSound.LIVE)
    await _expect_silence(live)
    _play(v2_ledfx)
    assert (await live.receive())["hits"] == {"kick": 7, "hat": 2}


async def test_nobody_listens_for_a_draft_that_has_ended(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    draft_id = await _draft(v2_ledfx, DraftSound.LIVE)
    await live.ask("subscribe_signals", 7, draft_id=draft_id, fps=60)
    assert len(v2_ledfx.signals._watchers) == 1
    v2_ledfx.drafts.end(draft_id)
    _play(v2_ledfx)
    await _expect_silence(live)
    assert v2_ledfx.signals._watchers == ()
    await live.send("close", 7)  # as always
    assert (await live.receive())["type"] == "ok"


@pytest.mark.parametrize("of_a_draft", [True, False])
async def test_nothing_goes_on_after_the_close(
    live: LiveClient, v2_ledfx: MagicMock, of_a_draft: bool
) -> None:
    draft_id = await _draft(v2_ledfx, DraftSound.TEST) if of_a_draft else None
    await live.ask("subscribe_signals", 7, draft_id=draft_id, fps=60)
    assert len(v2_ledfx.signals._watchers) == 1
    await live.send("close", 7)
    await _expect_silence(live)
    assert v2_ledfx.signals._watchers == ()
