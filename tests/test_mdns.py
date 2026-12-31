"""Mdns: one listener for every kind of search, and nothing left open."""

import asyncio
import gc
import logging
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from zeroconf import NotRunningException
from zeroconf.asyncio import AsyncServiceInfo

import ledfx.mdns
from ledfx.errors import Unavailable
from ledfx.mdns import Mdns
from tests.test_utilities.fake_mdns import Advertised, FakeMdns
from tests.test_utilities.sentences import refused_with

LAMPS = "_lamp._tcp.local."
FANS = "_fan._tcp.local."
KITCHEN = Advertised(f"kitchen.{LAMPS}", "kitchen.local.")
PORCH = Advertised(f"porch.{LAMPS}", "porch.local.")
CEILING = Advertised(f"ceiling.{FANS}", "ceiling.local.")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeMdns:
    fake = FakeMdns()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def mdns() -> Mdns:
    return Mdns([LAMPS, FANS])


async def search(mdns: Mdns, service_type: str = LAMPS) -> list[str]:
    """The names of the services that answer a short search, by name."""
    found: list[str] = []

    async def note(info: AsyncServiceInfo) -> None:
        found.append(info.name)

    await mdns.search(service_type, 0.05, note)
    return sorted(found)


async def test_a_search_finds_its_own_kind_once_each(
    fake: FakeMdns, mdns: Mdns
) -> None:
    """Though each answers several times, and one goes and comes back."""
    for service in (KITCHEN, PORCH, CEILING):
        fake.appear(service)
    assert await search(mdns) == [KITCHEN.name, PORCH.name]
    assert (fake.open_browsers, fake.open_zeroconfs) == (0, 0)


async def test_searches_at_once_share_one_listener(fake: FakeMdns, mdns: Mdns) -> None:
    fake.appear(KITCHEN)
    fake.appear(CEILING)
    assert await asyncio.gather(search(mdns), search(mdns), search(mdns, FANS)) == [
        [KITCHEN.name],
        [KITCHEN.name],
        [CEILING.name],
    ]
    assert fake.opened == 1
    assert (fake.open_browsers, fake.open_zeroconfs) == (0, 0)


async def test_a_search_asks_again_what_the_listener_knows_already(
    fake: FakeMdns, mdns: Mdns
) -> None:
    """So that it finds what is there now: the porch's went without a word."""
    fake.appear(KITCHEN)
    fake.appear(PORCH)
    async with mdns.listening():
        assert await search(mdns) == [KITCHEN.name, PORCH.name]
        del fake.services[PORCH.name]
        assert await search(mdns) == [KITCHEN.name]
        assert (fake.opened, fake.open_zeroconfs) == (1, 1)


async def test_a_search_hears_a_network_that_came_up_later(
    fake: FakeMdns, mdns: Mdns
) -> None:
    """The listener may be open since LedFx's start, before the Wi-Fi was."""
    fake.networks = {}
    fake.services = {KITCHEN.name: KITCHEN}
    async with mdns.listening():
        assert await search(mdns) == []
        fake.networks = {"home": 1}
        assert await search(mdns) == [KITCHEN.name]
        fake.networks = {"another": 2}
        fake.services = {PORCH.name: replace(PORCH, network="another")}
        assert await search(mdns) == [PORCH.name]
        assert fake.opened == 1


async def test_a_search_hears_a_network_whose_card_was_replaced(
    fake: FakeMdns, mdns: Mdns
) -> None:
    """A USB adapter that was pulled out and put back has the same address."""
    fake.networks = {"another": 2}
    fake.services = {
        KITCHEN.name: KITCHEN,
        PORCH.name: replace(PORCH, network="another"),
    }
    async with mdns.listening():
        for card in (1, 1, 3, 3, 4):
            fake.networks = {"home": card, "another": 2}
            assert await search(mdns) == [KITCHEN.name, PORCH.name]
        assert fake.opened == 1


async def test_a_search_goes_on_when_it_can_not_join_a_network(
    fake: FakeMdns,
    mdns: Mdns,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    joins = AsyncMock(side_effect=OSError(19, "No such device"))
    monkeypatch.setattr(ledfx.mdns.AsyncZeroconf, "async_update_interfaces", joins)
    fake.appear(KITCHEN)
    assert await search(mdns) == [KITCHEN.name]
    joins.assert_awaited_once()
    [warning] = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert "No such device" in warning.getMessage()


async def test_searches_that_start_together_join_the_networks_once(
    fake: FakeMdns, mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The close waits for that one join."""
    joins = 0

    async def slow_join(*_: object) -> None:
        nonlocal joins
        joins += 1
        await asyncio.sleep(0.01)

    monkeypatch.setattr(ledfx.mdns.AsyncZeroconf, "async_update_interfaces", slow_join)
    fake.appear(KITCHEN)
    assert await asyncio.gather(search(mdns), search(mdns)) == [[KITCHEN.name]] * 2
    assert joins == 1


async def test_a_search_that_is_stopped_while_it_joins_a_network_closes_that_too(
    fake: FakeMdns, mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """zeroconf leaves a socket open when it is cancelled halfway, or closed."""
    is_joining, may_join = asyncio.Event(), asyncio.Event()
    joined_while_open: list[int] = []

    async def slow_join(*_: object) -> None:
        is_joining.set()
        await may_join.wait()
        joined_while_open.append(fake.open_zeroconfs)

    monkeypatch.setattr(ledfx.mdns.AsyncZeroconf, "async_update_interfaces", slow_join)
    searching = asyncio.create_task(search(mdns))
    await is_joining.wait()
    searching.cancel()
    await asyncio.sleep(0.01)
    may_join.set()
    with pytest.raises(asyncio.CancelledError):
        await searching
    assert joined_while_open == [1]
    assert (fake.open_browsers, fake.open_zeroconfs) == (0, 0)


async def test_zeroconfs_own_error_is_not_logged_too(
    mdns: Mdns, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Another program can hold the port of mDNS, and LedFx tries again."""
    logger = logging.getLogger("zeroconf")

    def no_port() -> None:
        logger.error("Error when binding to port 5353")
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(ledfx.mdns, "AsyncZeroconf", no_port)
    with pytest.raises(Unavailable, match="Address already in use"):
        await search(mdns)
    assert caplog.records == []
    logger.error("something else")
    assert len(caplog.records) == 1


async def test_who_hears_is_told_once_until_the_service_has_gone(
    fake: FakeMdns, mdns: Mdns
) -> None:
    heard: list[str] = []
    async with mdns.hearing(LAMPS, heard.append):
        fake.appear(KITCHEN)
        fake.appear(KITCHEN)
        fake.appear(CEILING)
        assert heard == [KITCHEN.name]
        fake.leave(KITCHEN.name)
        fake.appear(KITCHEN)
        assert heard == [KITCHEN.name] * 2


async def test_a_question_is_asked_again_while_there_is_time(
    fake: FakeMdns, mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ledfx.mdns, "PAUSES_BETWEEN_QUESTIONS_S", (0.01, 0.01))
    # Far longer than the pauses, for a machine that is busy with something else.
    await mdns.ask(LAMPS, seconds=0.3)
    assert fake.questions == [LAMPS] * 3
    fake.questions.clear()
    monkeypatch.setattr(ledfx.mdns, "PAUSES_BETWEEN_QUESTIONS_S", (0.01, 5))
    await mdns.ask(LAMPS, seconds=0.3)
    assert fake.questions == [LAMPS] * 2


async def test_it_asks_no_more_when_the_time_is_over(
    fake: FakeMdns, mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows' clock is coarse: a sleep can end a little early."""
    sleep = asyncio.sleep

    async def sleep_less(seconds: float) -> None:
        await sleep(seconds * 0.5)

    monkeypatch.setattr(ledfx.mdns, "PAUSES_BETWEEN_QUESTIONS_S", (5,))
    monkeypatch.setattr(asyncio, "sleep", sleep_less)
    await mdns.ask(LAMPS, seconds=0.05)
    assert fake.questions == [LAMPS]


@pytest.mark.parametrize("steps", range(12))
async def test_a_search_that_is_stopped_soon_after_it_started_closes_all(
    fake: FakeMdns, mdns: Mdns, steps: int
) -> None:
    """Whatever it was at, so many steps of the loop after its start."""
    searching = asyncio.create_task(search(mdns))
    await asyncio.sleep(0)
    for _ in range(steps):
        await asyncio.sleep(0)
    searching.cancel()
    with pytest.raises(asyncio.CancelledError):
        await searching
    assert (fake.open_browsers, fake.open_zeroconfs) == (0, 0)


async def test_a_search_that_is_stopped_twice_still_closes_all(
    fake: FakeMdns, mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    is_closing = asyncio.Event()
    may_close = asyncio.Event()
    cancel = ledfx.mdns.AsyncServiceBrowser.async_cancel

    async def slow_cancel(browser: ledfx.mdns.AsyncServiceBrowser) -> None:
        is_closing.set()
        await may_close.wait()
        await cancel(browser)

    monkeypatch.setattr(ledfx.mdns.AsyncServiceBrowser, "async_cancel", slow_cancel)
    searching = asyncio.create_task(mdns.search(LAMPS, 5, ignore))
    async with asyncio.timeout(5):
        while not fake.questions:
            await asyncio.sleep(0.001)
    searching.cancel()
    await is_closing.wait()
    searching.cancel()
    with pytest.raises(asyncio.CancelledError):
        await searching
    may_close.set()
    await fake.until_closed()


async def test_one_search_that_is_stopped_leaves_the_other_its_listener(
    fake: FakeMdns, mdns: Mdns
) -> None:
    """Also when the first is stopped before the listener has started."""
    fake.appear(KITCHEN)
    first = asyncio.create_task(search(mdns))
    second = asyncio.create_task(search(mdns))
    await asyncio.sleep(0)
    first.cancel()
    assert await second == [KITCHEN.name]
    assert (fake.open_browsers, fake.open_zeroconfs) == (0, 0)


async def ignore(info: AsyncServiceInfo) -> None:
    """Whatever is found."""


@pytest.mark.usefixtures("fake")
async def test_a_search_that_is_stopped_as_the_start_fails_logs_no_error(
    mdns: Mdns, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """zeroconf's start fails when it is closed meanwhile."""
    is_starting = asyncio.Event()
    is_stopped = asyncio.Event()

    async def fails_once_stopped(zeroconf: object) -> None:
        is_starting.set()
        await is_stopped.wait()
        raise NotRunningException

    monkeypatch.setattr(
        ledfx.mdns.AsyncZeroconf, "async_wait_for_start", fails_once_stopped
    )
    searching = asyncio.create_task(search(mdns))
    await is_starting.wait()
    searching.cancel()
    with pytest.raises(asyncio.CancelledError):
        await searching
    is_stopped.set()
    await asyncio.sleep(0.01)
    del searching
    gc.collect()  # asyncio logs an error that nobody took when its task goes
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


@pytest.mark.usefixtures("fake")
async def test_a_search_that_cannot_start_is_refused(
    mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never_ready(zeroconf: object) -> None:
        raise NotRunningException

    monkeypatch.setattr(
        ledfx.mdns.AsyncZeroconf, "async_wait_for_start", never_ready, raising=False
    )
    with refused_with(Unavailable, "network_not_searched"):
        await search(mdns)


async def test_after_a_failure_the_next_search_tries_again(
    fake: FakeMdns, mdns: Mdns, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    with monkeypatch.context() as unplugged:
        unplugged.setattr(ledfx.mdns, "AsyncZeroconf", no_network)
        with pytest.raises(Unavailable, match="Network is unreachable"):
            await search(mdns)
    fake.appear(KITCHEN)
    assert await search(mdns) == [KITCHEN.name]
