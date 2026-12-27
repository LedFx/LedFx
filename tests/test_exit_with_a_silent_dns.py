"""LedFx's exit doesn't wait for a DNS server that never answers. Nothing can
interrupt a lookup, so no thread that the exit waits for may be inside one."""

import asyncio
import gc
import socket
import threading
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures.thread import _threads_queues
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from typing_extensions import override

from ledfx import updates
from ledfx.core import LedFxCore
from ledfx.devices.addresses import look_up
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.name_lookup import LedFxLoop, look_up_blocking, lookups_given_up
from ledfx.sendspin import SENDSPIN_AVAILABLE
from ledfx.snapcast.stream import SnapcastAudioStream
from ledfx.utilities.security_utils import safe_urlopen, validate_url_safety
from ledfx.utils import open_image
from tests.test_audio_restart import StartedCore, config_dir, run
from tests.test_core_shutdown import _core
from tests.test_missing_own_virtuals import write_config
from tests.test_utilities.fake_ledfx import fake_ledfx

__all__ = ["config_dir"]  # a fixture

URL = "http://pictures.example/a.png"
# Much longer than a stop takes that doesn't wait for the lookup.
SYSTEM_GIVES_UP_SECONDS = 4


class SilentDns:
    """Lets every lookup wait, until the system gives up or the test ends."""

    def __init__(self) -> None:
        self.threads: list[threading.Thread] = []
        self.system_gave_up = False
        self._asked = threading.Semaphore(0)
        self._answers = threading.Event()

    def getaddrinfo(self, host: str, *args: object) -> list[object]:
        self.threads.append(threading.current_thread())
        self._asked.release()
        if not self._answers.wait(SYSTEM_GIVES_UP_SECONDS):
            self.system_gave_up = True
        raise socket.gaierror(socket.EAI_AGAIN, f"no answer about {host}")

    def answers(self) -> None:
        self._answers.set()

    def wait_until_asked(self) -> None:
        assert self._asked.acquire(timeout=10), "nobody looked a name up"

    async def asked(self) -> None:
        async with asyncio.timeout(10):
            while not self._asked.acquire(blocking=False):
                await asyncio.sleep(0.005)


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[SilentDns]:
    silent = SilentDns()
    monkeypatch.setattr(socket, "getaddrinfo", silent.getaddrinfo)
    yield silent
    silent.answers()
    for thread in silent.threads:
        thread.join(10)


async def look_a_device_up() -> None:
    await look_up("strip.example")


async def ask_a_website() -> None:
    async with aiohttp.ClientSession() as session, session.get(URL):
        pass


async def connect() -> None:
    await asyncio.open_connection("server.example", 80)


async def download_a_picture() -> None:
    await asyncio.to_thread(open_image, URL)


async def check_an_address() -> None:
    await asyncio.to_thread(validate_url_safety, URL, True)


async def download_after_a_redirect() -> None:
    await asyncio.to_thread(safe_urlopen, URL, 5)


@pytest.mark.parametrize(
    "work",
    [
        look_a_device_up,
        ask_a_website,
        connect,
        download_a_picture,
        check_an_address,
        download_after_a_redirect,
    ],
)
def test_the_exit_does_not_wait_for_a_lookup(
    dns: SilentDns, work: Callable[[], Awaitable[None]]
) -> None:
    async def stop_while_it_is_looked_up() -> None:
        core = _core()
        core.audio_device_monitor = None
        core.thread_executor = ThreadPoolExecutor()
        asyncio.get_running_loop().set_default_executor(core.thread_executor)
        request = asyncio.ensure_future(work())
        await dns.asked()

        assert await core.async_stop(0) == 0

        assert not dns.system_gave_up
        await asyncio.gather(request, return_exceptions=True)

    loop = LedFxLoop()
    try:
        loop.run_until_complete(stop_while_it_is_looked_up())
    finally:
        loop.close()
    # The process can end too.
    assert not any(is_waited_for_at_the_end(thread) for thread in dns.threads)


def test_ledfx_looks_names_up_on_threads_that_the_exit_leaves(
    dns: SilentDns, tmp_path: Path
) -> None:
    core = LedFxCore(config_dir=str(tmp_path))
    try:
        with pytest.raises(OutputNotReady):
            core.loop.run_until_complete(look_up("strip.example", timeout=0.05))
    finally:
        core.loop.close()
        core.thread_executor.shutdown(wait=False)
    assert not is_waited_for_at_the_end(dns.threads[0])


@pytest.mark.parametrize("work", [download_a_picture, check_an_address])
def test_an_open_request_ends_as_ledfx_stops(
    dns: SilentDns, work: Callable[[], Awaitable[None]]
) -> None:
    """The HTTP server's stop waits for the requests it is answering."""

    async def stop_with_an_open_request() -> None:
        core = _core()
        core.audio_device_monitor = None
        request = asyncio.ensure_future(work())
        await dns.asked()

        async def wait_for_the_request() -> None:
            await asyncio.wait({request})

        core.http = MagicMock(stop=AsyncMock(side_effect=wait_for_the_request))
        await core.async_stop(0)

        assert not dns.system_gave_up
        await asyncio.gather(request, return_exceptions=True)

    loop = LedFxLoop()
    try:
        loop.run_until_complete(stop_with_an_open_request())
    finally:
        loop.close()


def test_a_name_that_is_looked_up_already_takes_no_second_thread(
    dns: SilentDns,
) -> None:
    """A device tries again and again while the DNS server is silent."""

    async def try_again_and_again() -> None:
        for host in ("strip.example", "strip.example", "lamp.example"):
            with pytest.raises(OutputNotReady):
                await look_up(host, timeout=0.05)
        assert len(dns.threads) == 2

        waiting = asyncio.ensure_future(look_up("strip.example", timeout=10))
        await asyncio.sleep(0)
        dns.answers()
        with pytest.raises(OutputNotReady, match="no answer about strip.example"):
            await waiting
        assert len(dns.threads) == 2

        # Answered: the next one asks anew.
        with pytest.raises(OutputNotReady):
            await look_up("strip.example", timeout=10)
        assert len(dns.threads) == 3

    loop = LedFxLoop()
    try:
        loop.run_until_complete(try_again_and_again())
    finally:
        loop.close()


def test_a_failure_that_nobody_waits_for_is_not_logged(dns: SilentDns) -> None:
    logged: list[dict[str, object]] = []

    def record(loop: asyncio.AbstractEventLoop, context: dict[str, object]) -> None:
        logged.append(context)

    async def stop_waiting() -> None:
        with pytest.raises(OutputNotReady):
            await look_up("strip.example", timeout=0.05)
        dns.answers()
        await asyncio.to_thread(dns.threads[0].join, 10)
        await asyncio.sleep(0.01)

    loop = LedFxLoop()
    loop.set_exception_handler(record)
    try:
        loop.run_until_complete(stop_waiting())
        gc.collect()
    finally:
        loop.close()
    assert logged == []


def test_no_lookup_begins_while_ledfx_stops(dns: SilentDns) -> None:
    with lookups_given_up(), pytest.raises(OSError, match="LedFx is stopping"):
        look_up_blocking("pictures.example", 80)
    assert dns.threads == []

    # After a restart in the same process, names are looked up again.
    dns.answers()
    with pytest.raises(socket.gaierror):
        look_up_blocking("pictures.example", 80)


async def test_a_client_that_looks_for_updates_has_its_answer_in_time(
    dns: SilentDns, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.05)

    what_ledfx_knows = updates.Updates(fake_ledfx())

    check = await what_ledfx_knows.look_for_client(asked_by_user=True)

    assert check == ("check_failed", None)
    assert what_ledfx_knows.known().status == "check_failed"
    assert not dns.system_gave_up
    await dns.asked()
    assert not is_waited_for_at_the_end(dns.threads[0])


def is_waited_for_at_the_end(looking_up: threading.Thread) -> bool:
    """Python waits for the threads of every executor as it ends, daemons too."""
    return not looking_up.daemon or looking_up in _threads_queues


class ReleaseThatStarts(StartedCore):
    dns: SilentDns
    gave_up_before_the_lights = True

    @override
    async def _start_output(self, pause_all: bool) -> None:
        self.gave_up_before_the_lights = self.dns.system_gave_up
        await super()._start_output(pause_all)

    @override
    async def when_started(self) -> None:
        await self.dns.asked()


def test_neither_the_lights_nor_the_exit_wait_for_the_check_at_the_start(
    dns: SilentDns, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    write_config(config_dir, {"scan_on_startup": False, "check_for_updates": True})
    core = ReleaseThatStarts(str(config_dir))
    core.dns = dns

    run(core)

    assert not core.gave_up_before_the_lights
    assert not dns.system_gave_up
    assert not is_waited_for_at_the_end(dns.threads[0])


def hear_nothing(*args: object) -> None:
    pass


def test_a_snapserver_is_looked_up_on_a_thread_that_the_exit_leaves(
    dns: SilentDns,
) -> None:
    stream = SnapcastAudioStream({"host": "snap.example"}, hear_nothing)
    stream.start()
    try:
        dns.wait_until_asked()
    finally:
        stream.close()
    assert not is_waited_for_at_the_end(dns.threads[0])


@pytest.mark.skipif(not SENDSPIN_AVAILABLE, reason="aiosendspin needs Python 3.12")
def test_a_sendspin_server_is_looked_up_on_a_thread_that_the_exit_leaves(
    dns: SilentDns,
) -> None:
    from ledfx.sendspin.stream import SendspinAudioStream

    stream = SendspinAudioStream(
        {"server_url": "ws://sendspin.example:8927/sendspin"},
        hear_nothing,
        instance_id="test",
    )
    stream.start()
    try:
        dns.wait_until_asked()
    finally:
        stream.close()
    assert not is_waited_for_at_the_end(dns.threads[0])
