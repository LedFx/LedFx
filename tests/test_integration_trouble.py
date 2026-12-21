"""What an integration tells people about why it is not connected
(Integration.trouble)."""

import asyncio
from collections.abc import Callable
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import paho.mqtt.client as mqtt
import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.integrations import Integration, Status
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.integrations.qlc import QLC
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loopback_broker import (
    BAD_LOGIN,
    NOT_AUTHORISED,
    SERVER_UNAVAILABLE,
    LoopbackBroker,
)

# What a library's error can hold, and a person must never be shown.
SECRET_ERROR = "GET http://192.0.2.9/api/secret-token/state failed"

both_kinds = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])


@pytest.fixture(autouse=True)
def no_lookup_of_this_machines_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hass_module, "extract_ip", lambda: "127.0.0.1")


def _integration(kind: str, port: int = 1, host: str = "127.0.0.1") -> Integration:
    """One that is switched off."""
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.thread_executor = None  # the loop's own
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    ledfx.scenes.last_activated.return_value = None
    if kind == "qlc":
        return QLC(ledfx, QLC.Config(ip_address=host, port=port), False, None)
    if kind == "mqtt":
        config = MQTT.Config(topic="ledfx", ip_address=host, port=port)
        return MQTT(ledfx, config, False, {})
    login = MQTT_HASS.Config(
        ip_address=host, port=port, username="someone", password="hunter2"
    )
    return MQTT_HASS(ledfx, login, False, {})


# QLC+ serves its virtual console, so that LedFx goes on to the websocket.
serves_console = patch(
    "ledfx.integrations.qlc.QLCWebsocketClient.read_console",
    AsyncMock(return_value=[]),
)


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


def _reason(integration: Integration) -> str | None:
    trouble = integration.trouble
    return None if trouble is None else trouble.reason


async def _until_reason(integration: Integration, reason: str) -> None:
    await _until(lambda: _reason(integration) == reason)


async def _broker(answer: int = 0) -> LoopbackBroker:
    broker = LoopbackBroker(answer)
    await broker.start()
    return broker


@both_kinds
async def test_no_trouble_until_something_fails(kind: str) -> None:
    broker = await _broker()
    broker.answers.clear()
    integration = _integration(kind, broker.port)
    assert integration.trouble is None
    await integration.activate()
    await asyncio.sleep(0.05)
    assert (integration.status, integration.trouble) == (Status.CONNECTING, None)

    broker.answers.set()
    await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_a_broker_that_goes_away(kind: str) -> None:
    """First lost, then not answering: one trouble, since the loss."""
    broker = await _broker()
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)

    broker.stop()
    await _until_reason(integration, "The connection to 127.0.0.1 was lost")
    lost = integration.trouble
    await _until_reason(integration, "No answer from 127.0.0.1")
    assert integration.status == Status.CONNECTING
    assert lost is not None and integration.trouble is not None
    assert integration.trouble.since == lost.since

    await integration.deactivate_and_wait()
    assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)


@both_kinds
async def test_a_connection_that_comes_back_ends_the_trouble(kind: str) -> None:
    broker = await _broker()
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)

    broker.answers.clear()
    broker.drop_connections()
    await _until_reason(integration, "The connection to 127.0.0.1 was lost")
    await _until(broker.has_connections)
    broker.drop_connections()  # this one before its answer
    await _until_reason(integration, "127.0.0.1 did not answer as an MQTT broker does")

    broker.answers.set()
    await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (
            NOT_AUTHORISED,
            "The MQTT broker at 127.0.0.1 did not accept the user name or password",
        ),
        (
            BAD_LOGIN,
            "The MQTT broker at 127.0.0.1 did not accept the user name or password",
        ),
        (SERVER_UNAVAILABLE, "The MQTT broker at 127.0.0.1 refused the connection"),
    ],
)
async def test_a_refusal_stays_the_reason(kind: str, answer: int, reason: str) -> None:
    """Also once the broker has closed the connection it refused."""
    broker = await _broker(answer)
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until_reason(integration, reason)
    first = integration.trouble

    broker.drop_connections()
    await asyncio.sleep(0.05)
    assert integration.trouble == first
    assert integration.status == Status.CONNECTING
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_something_that_is_no_mqtt_broker(kind: str) -> None:
    broker = await _broker()
    broker.answers.clear()
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(broker.has_connections)
    broker.drop_connections()
    await _until_reason(integration, "127.0.0.1 did not answer as an MQTT broker does")
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_the_failure_of_a_replaced_client_does_not_count(kind: str) -> None:
    broker = await _broker()
    integration = _integration(kind, broker.port)
    assert isinstance(integration, (MQTT, MQTT_HASS))
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)

    replaced = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    integration._mqtt.on_connect_fail(replaced, None)
    await asyncio.sleep(0.01)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


async def test_a_failure_after_the_switch_off_is_no_trouble() -> None:
    integration = _integration("qlc")
    await integration.activate()
    await integration.deactivate()
    integration._failed("No answer from 127.0.0.1")
    assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)


async def _after_connecting(integration: Integration) -> str | None:
    """Switch it on, and return the reason it gives once an attempt failed."""
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    reason = _reason(integration)
    assert reason is not None
    assert "secret-token" not in reason and "192.0.2.9" not in reason
    return reason


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (OutputNotReady(SECRET_ERROR), "No answer from 127.0.0.1"),
        (
            OutputNotReady(SECRET_ERROR, told="Its address could not be found"),
            "Its address could not be found",
        ),
        (RuntimeError(SECRET_ERROR), "LedFx could not connect to 127.0.0.1"),
    ],
)
async def test_qlc_gives_up_when_the_address_is_not_found(
    error: Exception, reason: str
) -> None:
    integration = _integration("qlc")
    with patch("ledfx.integrations.qlc.look_up", AsyncMock(side_effect=error)):
        assert await _after_connecting(integration) == reason
    assert integration.status == Status.DISCONNECTED
    await integration.deactivate()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            aiohttp.ClientConnectorError(MagicMock(), OSError(SECRET_ERROR)),
            "No answer from 127.0.0.1",
        ),
        (aiohttp.ServerTimeoutError(SECRET_ERROR), "No answer from 127.0.0.1"),
        (
            aiohttp.WSServerHandshakeError(MagicMock(), (), message=SECRET_ERROR),
            "127.0.0.1 did not answer as QLC+ does",
        ),
        (
            aiohttp.ServerDisconnectedError(SECRET_ERROR),
            "127.0.0.1 did not answer as QLC+ does",
        ),
        (
            aiohttp.TooManyRedirects(MagicMock(), (), message=SECRET_ERROR),
            "127.0.0.1 did not answer as QLC+ does",
        ),
    ],
)
async def test_qlc_tries_again_after_a_failure(
    error: aiohttp.ClientError, reason: str
) -> None:
    integration = _integration("qlc")
    address = IPv4Address("127.0.0.1")
    with (
        serves_console,
        patch("ledfx.integrations.qlc.look_up", AsyncMock(return_value=address)),
        patch("aiohttp.ClientSession.ws_connect", AsyncMock(side_effect=error)),
    ):
        assert await _after_connecting(integration) == reason
        assert integration.status == Status.CONNECTING
        await integration.deactivate()
    assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)


@pytest.mark.parametrize(
    "error", [RuntimeError("late"), OutputNotReady("late"), UnicodeError("late")]
)
async def test_a_failure_of_an_older_activation_does_not_count(
    error: Exception,
) -> None:
    """Switched off and on while its first look-up runs, which then fails."""
    integration = _integration("qlc")
    first_fails = asyncio.Event()

    async def first_one_fails(*_: object) -> IPv4Address:
        if look_up.await_count > 1:
            return IPv4Address("127.0.0.1")
        await first_fails.wait()
        raise error

    look_up = AsyncMock(side_effect=first_one_fails)
    with (
        serves_console,
        patch("ledfx.integrations.qlc.look_up", look_up),
        patch("aiohttp.ClientSession.ws_connect", AsyncMock(return_value=AsyncMock())),
    ):
        await integration.activate()
        await _until(lambda: look_up.await_count == 1)
        await integration.deactivate()
        await integration.activate()
        await _until(lambda: integration.status == Status.CONNECTED)

        first_fails.set()
        await asyncio.sleep(0.01)
    assert (integration.status, integration.trouble) == (Status.CONNECTED, None)
    await integration.deactivate()


async def test_qlc_has_no_trouble_once_it_is_connected() -> None:
    integration = _integration("qlc")
    address = IPv4Address("127.0.0.1")
    answers = AsyncMock(side_effect=[aiohttp.ClientError(), AsyncMock()])
    with (
        serves_console,
        patch("ledfx.integrations.qlc.look_up", AsyncMock(return_value=address)),
        patch("ledfx.integrations.qlc.RETRY_AFTER", 0.05),
        patch("aiohttp.ClientSession.ws_connect", answers),
    ):
        await _after_connecting(integration)
        await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate()


every_kind = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass", "qlc"])


@every_kind
@pytest.mark.parametrize("host", ["broker..local", "a" * 70])
async def test_a_host_that_can_not_exist(kind: str, host: str) -> None:
    integration = _integration(kind, host=host)
    assert await _after_connecting(integration) == f"{host} is not the name of a host"
    assert integration.status == Status.DISCONNECTED
    await integration.deactivate_and_wait()


@every_kind
@pytest.mark.parametrize(
    ("address", "shown"),
    [
        ("mqtt://someone:hunter2@broker", "broker"),
        ("someone:hunter2@broker", "broker"),
        ("someone:hun/ter2@broker", "the address in its settings"),
    ],
)
async def test_a_login_in_the_address_is_not_shown(
    kind: str, address: str, shown: str
) -> None:
    integration = _integration(kind, host=address)
    refused = aiohttp.ClientConnectorError(MagicMock(), OSError())
    localhost = AsyncMock(return_value=IPv4Address("127.0.0.1"))
    with (
        patch("socket.create_connection", side_effect=OSError),
        patch("ledfx.integrations.qlc.look_up", localhost),
        patch("aiohttp.ClientSession.get", side_effect=refused),
    ):
        assert await _after_connecting(integration) == f"No answer from {shown}"
        integration._show_connected(True)
        integration._show_connected(False)
        assert _reason(integration) == f"The connection to {shown} was lost"
        await integration.deactivate_and_wait()
    assert integration.address == (shown if shown == "broker" else None)


@both_kinds
@pytest.mark.parametrize(
    ("failing", "error", "reason"),
    [
        ("socket.create_connection", OSError, "No answer from 127.0.0.1"),
        (
            "paho.mqtt.client.Client.connect_async",
            ValueError,
            "LedFx could not connect to 127.0.0.1",
        ),
    ],
)
async def test_an_error_of_paho_is_not_quoted(
    kind: str, failing: str, error: type[Exception], reason: str
) -> None:
    integration = _integration(kind)
    with patch(failing, side_effect=error(SECRET_ERROR)):
        assert await _after_connecting(integration) == reason
        await integration.deactivate_and_wait()
