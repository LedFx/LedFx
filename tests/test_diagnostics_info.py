"""The diagnostics WLED info request starts on the loop from the render
thread (#2183)."""

import logging
import threading
from collections.abc import Callable

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from ledfx.effects.utils import get_info
from ledfx.effects.utils.get_info import WledInfo
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread


def test_the_info_request_runs_on_the_loop_when_asked_from_another_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answered_on_threads: list[int | None] = []
    answered = threading.Event()

    async def answer_at_once(
        session: aiohttp.ClientSession,
        ip_address: str,
        callback: Callable[[WledInfo], None],
    ) -> None:
        answered_on_threads.append(threading.get_ident())
        answered.set()

    monkeypatch.setattr(get_info, "fetch_info", answer_at_once)

    with loop_running_in_another_thread() as running:
        # Debug mode makes asyncio refuse loop calls from another thread.
        running.loop.set_debug(True)

        # As LogSecHelper.log_sec does, on the render thread.
        get_info.get_info_async(running.loop, "192.0.2.1", _ignore_info)

        assert answered.wait(timeout=5)
        loop_thread_id = running.thread.ident
    assert answered_on_threads == [loop_thread_id]


def _ignore_info(info: WledInfo) -> None:
    """The diagnostics callback; this test checks only where the request runs."""


async def _device_answering(body: str) -> TestServer:
    """A device whose /json/info answers with body."""

    async def info(request: web.Request) -> web.Response:
        return web.Response(text=body, content_type="application/json")

    app = web.Application()
    app.router.add_get("/json/info", info)
    server = TestServer(app)
    await server.start_server()
    return server


async def test_a_device_answering_with_bad_json_is_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = await _device_answering("not json")
    answers: list[WledInfo] = []
    try:
        async with aiohttp.ClientSession() as session:
            await get_info.fetch_info(
                session, f"{server.host}:{server.port}", answers.append
            )
    finally:
        await server.close()

    assert answers == []
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


async def test_a_failing_callback_is_not_reported_as_a_fetch_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = await _device_answering('{"name": "WLED-Kitchen"}')

    def fail(info: WledInfo) -> None:
        raise KeyError("leds")

    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(KeyError):
                await get_info.fetch_info(session, f"{server.host}:{server.port}", fail)
    finally:
        await server.close()

    assert not [r for r in caplog.records if "Error fetching info" in r.getMessage()]
