"""search_network: a search that is stopped leaves nothing open."""

import asyncio
import gc
import logging

import pytest
from zeroconf import NotRunningException
from zeroconf.asyncio import AsyncServiceInfo

from ledfx import mdns_manager
from ledfx.errors import Unavailable
from ledfx.mdns_manager import search_network
from tests.test_utilities.fake_mdns import FakeMdns


async def ignore(info: AsyncServiceInfo) -> None:
    """Nothing is advertised."""


@pytest.mark.parametrize("steps", range(6))
async def test_a_search_that_is_stopped_soon_after_it_started_closes_all(
    monkeypatch: pytest.MonkeyPatch, steps: int
) -> None:
    """Whatever it was at, so many steps of the loop after its start."""
    mdns = FakeMdns()
    mdns.install(monkeypatch, mdns_manager)
    search = asyncio.create_task(search_network("_x._tcp.local.", 5, ignore))
    await asyncio.sleep(0)
    for _ in range(steps):
        await asyncio.sleep(0)
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)


async def test_a_search_that_is_stopped_as_the_start_fails_logs_no_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """zeroconf's start fails when it is closed meanwhile."""
    FakeMdns().install(monkeypatch, mdns_manager)
    is_starting = asyncio.Event()
    is_stopped = asyncio.Event()

    async def fails_once_stopped(zeroconf: object) -> None:
        is_starting.set()
        await is_stopped.wait()
        raise NotRunningException

    monkeypatch.setattr(
        mdns_manager.AsyncZeroconf, "async_wait_for_start", fails_once_stopped
    )
    search = asyncio.create_task(search_network("_x._tcp.local.", 5, ignore))
    await is_starting.wait()
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    is_stopped.set()
    await asyncio.sleep(0.01)
    del search
    gc.collect()  # asyncio logs an error that nobody took when its task goes
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


async def test_a_search_that_cannot_start_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mdns = FakeMdns()
    mdns.install(monkeypatch, mdns_manager)

    async def never_ready(zeroconf: object) -> None:
        raise NotRunningException

    monkeypatch.setattr(
        mdns_manager.AsyncZeroconf, "async_wait_for_start", never_ready, raising=False
    )
    with pytest.raises(Unavailable, match="mDNS did not start"):
        await search_network("_x._tcp.local.", 5, ignore)
