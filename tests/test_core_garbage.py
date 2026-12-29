"""LedFx keeps what it started with out of the garbage collector's sight."""

import asyncio
import gc
import weakref
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from ledfx.configuration.models import VirtualEntry
from ledfx.core import LedFxCore, freeze_what_came_since, freeze_what_stays
from ledfx.effects.audio import MIC_RATE, AudioAnalysisSource
from ledfx.log_queue import LogQueue
from ledfx.virtuals import VirtualManager
from tests.test_utilities.what_stays import freeze_modules_and_tests


@pytest.fixture(autouse=True, scope="module")
def nothing_of_these_tests_stays_frozen() -> Iterator[None]:
    yield
    freeze_modules_and_tests()  # as they were before


class Part:
    """One half of a reference cycle, such as a stopped LedFx is full of."""

    other: "Part"


def make_garbage() -> weakref.ref[Part]:
    part, part.other = Part(), Part()
    part.other.other = part
    return weakref.ref(part)


def parts_in_sight() -> int:
    """How many parts the collector still looks at: it leaves out the frozen ones."""
    return sum(type(thing) is Part for thing in gc.get_objects())


def test_it_collects_the_garbage_of_the_start_first() -> None:
    garbage = make_garbage()

    freeze_what_stays()

    assert garbage() is None
    assert gc.get_freeze_count() > 0


def test_a_restart_collects_the_ledfx_that_was_frozen_before() -> None:
    old = Part()
    old.other = old
    seen = weakref.ref(old)
    freeze_what_stays()
    del old
    gc.collect()
    assert seen() is not None, "frozen: no collection sees it"

    freeze_what_stays()

    assert seen() is None


def test_what_came_since_is_frozen_without_a_collection() -> None:
    collections: list[str] = []

    def count(phase: str, info: dict[str, int]) -> None:
        collections.append(phase)

    freeze_what_stays()
    gc.disable()
    new = [Part() for _ in range(100)]
    before = parts_in_sight()
    gc.callbacks.append(count)
    try:
        freeze_what_came_since()
    finally:
        gc.callbacks.remove(count)
        gc.enable()

    assert (before, parts_in_sight()) == (len(new), 0)
    assert collections == []


@pytest.fixture
def core(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LedFxCore]:
    """A LedFx that starts without its web server."""
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr(
        "ledfx.core.HttpServer",
        MagicMock(return_value=MagicMock(start=AsyncMock(), stop=AsyncMock())),
    )
    ledfx = LedFxCore(str(tmp_path), offline_mode=True)
    try:
        yield ledfx
    finally:
        ledfx.loop.close()


def test_ledfx_collects_garbage_only_before_the_first_light(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    happened: list[tuple[str, bool]] = []

    def note(what: str) -> None:
        happened.append((what, gc.isenabled()))

    create = VirtualManager.create_from_config

    def create_virtuals(
        self: VirtualManager, config: list[VirtualEntry], pause_all: bool = False
    ) -> None:
        note("lights")
        create(self, config, pause_all=pause_all)

    monkeypatch.setattr("ledfx.core.freeze_what_stays", lambda: note("collected"))
    monkeypatch.setattr("ledfx.core.freeze_what_came_since", lambda: note("frozen"))
    monkeypatch.setattr(VirtualManager, "create_from_config", create_virtuals)

    core.loop.run_until_complete(
        core._start_or_stop_on_failure(open_ui=False, pause_all=False)
    )
    note("started")
    core.loop.run_until_complete(core.async_stop(4))

    assert happened == [
        ("collected", False),
        ("lights", False),
        ("frozen", False),
        ("started", True),
    ]


def test_the_closed_sound_keeps_nothing_of_a_stopped_ledfx(core: LedFxCore) -> None:
    """What a cache of the class holds, a restart couldn't collect."""
    source = core.audio_service.start_source()
    source._raw_audio_sample = np.zeros(MIC_RATE // 60, dtype=np.float32)
    source.onset()
    assert AudioAnalysisSource.onset.cache_info().currsize > 0

    core.loop.run_until_complete(core.audio_service.close())

    assert AudioAnalysisSource.onset.cache_info().currsize == 0


def test_python_collects_garbage_again_after_a_start_that_failed(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(open_ui: bool, pause_all: bool) -> None:
        assert not gc.isenabled()
        raise RuntimeError("no start")

    stop = MagicMock()
    monkeypatch.setattr(core, "async_start", fail)
    monkeypatch.setattr(core, "loop_exception_handler", MagicMock())
    monkeypatch.setattr(core, "stop", stop)

    core.loop.run_until_complete(
        core._start_or_stop_on_failure(open_ui=False, pause_all=False)
    )

    stop.assert_called_once_with(1)
    assert gc.isenabled()


def test_a_stop_in_the_middle_of_the_start_leaves_the_collections_on(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def start_that_never_ends(**_options: bool) -> None:
        core.loop.call_soon(core.loop.stop)
        await core.loop.create_future()

    monkeypatch.setattr(core, "async_start", start_that_never_ends)
    try:
        core.start()

        assert gc.isenabled()
    finally:
        for task in asyncio.all_tasks(core.loop):
            task.cancel()
        core.loop.stop()
        core.loop.run_forever()  # one round, for the cancelled start
        gc.enable()
