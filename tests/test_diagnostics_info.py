"""The diagnostics WLED info request starts on the loop from the render
thread (#2183)."""

import threading
from collections.abc import Callable

import aiohttp
import pytest

from ledfx.effects.utils import get_info
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread


def test_the_info_request_runs_on_the_loop_when_asked_from_another_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answered_on_threads: list[int | None] = []
    answered = threading.Event()

    async def answer_at_once(
        session: aiohttp.ClientSession,
        ip_address: str,
        callback: Callable[[dict[str, object]], None],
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


def _ignore_info(info: dict[str, object]) -> None:
    """The diagnostics callback; this test checks only where the request runs."""
