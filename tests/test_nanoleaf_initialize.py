"""NanoleafDevice.async_initialize keeps its HTTP calls off the event loop.

Each call has a timeout, so an unreachable panel can't hang startup (#1952).
"""

import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from requests import ConnectTimeout

from ledfx.devices import NetworkedDevice
from ledfx.devices import nanoleaf as nanoleaf_module
from ledfx.devices.nanoleaf import NanoleafDevice

PANELS = {"layout": {"positionData": [{"x": 0, "y": 0, "panelId": 7}]}}


def _device(auth_token: str) -> NanoleafDevice:
    config = NanoleafDevice.config_model().model_validate(
        {"name": "panels", "ip_address": "192.0.2.10", "auth_token": auth_token}
    )
    return NanoleafDevice(MagicMock(), config)


class _Http:
    """Fake requests.get/post that records the thread and timeout of each call."""

    def __init__(self, info: dict[str, object]) -> None:
        self.info = info
        self.calls: list[tuple[str, int, object]] = []

    def _answer(self, method: str, url: str, **kwargs: object) -> SimpleNamespace:
        self.calls.append((method, threading.get_ident(), kwargs.get("timeout")))
        if url.endswith("/new"):
            body: dict[str, object] = {"auth_token": "tok"}
        elif url.endswith("/length"):
            body = {"numLEDs": 3}
        else:
            body = self.info
        return SimpleNamespace(status_code=200, json=lambda: body)

    def get(self, url: str, **kwargs: object) -> SimpleNamespace:
        return self._answer("get", url, **kwargs)

    def post(self, url: str, **kwargs: object) -> SimpleNamespace:
        return self._answer("post", url, **kwargs)


@pytest.mark.parametrize(
    "info",
    [{"model": "NL22", "panelLayout": PANELS}, {"model": "NL67"}],
    ids=["panel-layout", "length-fallback"],
)
async def test_http_calls_run_off_the_loop_with_a_timeout(
    info: dict[str, object],
) -> None:
    device = _device(auth_token="")
    http = _Http(info)
    loop_thread = threading.get_ident()
    with (
        patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
        # Applying the fetched config builds the UDP sender; not under test.
        patch.object(NanoleafDevice, "update_config"),
        patch.object(NanoleafDevice, "setup_subdevice"),
        patch.object(nanoleaf_module.requests, "get", http.get),
        patch.object(nanoleaf_module.requests, "post", http.post),
    ):
        await device.async_initialize()

    methods = [method for method, _, _ in http.calls]
    assert methods[0] == "post"  # the token, since none was saved
    assert len(methods) == (3 if "panelLayout" not in info else 2)
    for method, thread, timeout in http.calls:
        assert thread != loop_thread, f"{method} ran on the event loop"
        assert timeout is not None, f"{method} has no timeout"


async def test_an_info_timeout_is_a_value_error() -> None:
    device = _device(auth_token="tok")

    def timeout(url: str, **kwargs: object) -> SimpleNamespace:
        raise ConnectTimeout("no answer")

    with (
        patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
        patch.object(nanoleaf_module.requests, "get", timeout),
        pytest.raises(ValueError, match="could not fetch Nanoleaf info"),
    ):
        await device.async_initialize()


@pytest.mark.parametrize(
    "info",
    [{"model": "NL22", "panelLayout": PANELS}, {"model": "NL67"}],
    ids=["panel-layout", "length-fallback"],
)
async def test_a_result_from_a_changed_address_is_refused(
    info: dict[str, object],
) -> None:
    device = _device(auth_token="tok")
    http = _Http(info)

    def moving_get(url: str, **kwargs: object) -> SimpleNamespace:
        # The device is edited while the request is in flight.
        device._config = device._config.with_values(ip_address="192.0.2.99")
        return http.get(url, **kwargs)

    with (
        patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
        patch.object(NanoleafDevice, "update_config") as update_config,
        patch.object(nanoleaf_module.requests, "get", moving_get),
        pytest.raises(ValueError, match="address changed"),
    ):
        await device.async_initialize()
    update_config.assert_not_called()
