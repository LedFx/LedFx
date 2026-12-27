"""LedFx keeps what it started with out of the garbage collector's sight."""

import gc
import weakref
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.core import LedFxCore, freeze_what_stays
from ledfx.log_queue import LogQueue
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


def test_ledfx_freezes_once_it_has_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze = MagicMock()
    monkeypatch.setattr("ledfx.core.freeze_what_stays", freeze)
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr(
        "ledfx.core.HttpServer",
        MagicMock(return_value=MagicMock(start=AsyncMock(), stop=AsyncMock())),
    )
    core = LedFxCore(str(tmp_path), offline_mode=True)
    try:
        core.loop.run_until_complete(core.async_start())
        freeze.assert_called_once_with()
        core.loop.run_until_complete(core.async_stop(4))
    finally:
        core.loop.close()
