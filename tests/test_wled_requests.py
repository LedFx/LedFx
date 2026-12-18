"""WLED's JSON API helpers: requests blocks, so it runs off the loop."""

import threading

import pytest
import requests

from ledfx.utils import WLED


def ok_response() -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    return response


async def test_a_wled_request_runs_off_the_event_loop() -> None:
    loop_thread = threading.current_thread()
    request_threads: list[threading.Thread] = []

    def get(url: str, *, timeout: float) -> requests.Response:
        request_threads.append(threading.current_thread())
        return ok_response()

    await WLED._wled_request(get, "192.0.2.1", "json/info")

    assert len(request_threads) == 1
    assert request_threads[0] is not loop_thread


async def test_a_failed_wled_request_is_reported_as_a_value_error() -> None:
    def get(url: str, *, timeout: float) -> requests.Response:
        raise requests.ConnectionError("unreachable")

    with pytest.raises(ValueError, match="Failed to connect"):
        await WLED._wled_request(get, "192.0.2.1", "json/info")
