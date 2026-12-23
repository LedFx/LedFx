"""What an integration tells people about why it is not connected
(Integration.trouble)."""

import asyncio
import itertools
import logging
import socket
import time
from collections.abc import Callable
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import paho.mqtt.client as mqtt
import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.devices.addresses import ADDRESS_NOT_USABLE
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.integrations import Integration, NotAHostName, Status
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.integrations.qlc import QLC
from ledfx.trouble import TroubleCode
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loopback_broker import (
    BAD_LOGIN,
    NOT_AUTHORISED,
    SERVER_UNAVAILABLE,
    LoopbackBroker,
)
from tests.test_utilities.recorded_troubles import RecordedTroubles
from tests.test_utilities.stand_in_qlc import StandInQlc

# What a library's error can hold, and a person must never be shown.
SECRET_ERROR = "GET http://192.0.2.9/api/secret-token/state failed"

both_kinds = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])


@pytest.fixture(autouse=True)
def no_lookup_of_this_machines_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")


@pytest.fixture(autouse=True)
def paho_connects_again_soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its own wait is a second, also when it is told to stop meanwhile."""

    def wait(client: mqtt.Client) -> None:
        time.sleep(0.1)

    monkeypatch.setattr(mqtt.Client, "_reconnect_wait", wait)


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


def _code(integration: Integration) -> TroubleCode | None:
    trouble = integration.trouble
    return None if trouble is None else trouble.code


@pytest.fixture
def troubles(monkeypatch: pytest.MonkeyPatch) -> RecordedTroubles:
    return RecordedTroubles(monkeypatch)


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
async def test_a_broker_that_goes_away(kind: str, troubles: RecordedTroubles) -> None:
    """First lost, then not answering: one trouble, since the loss."""
    broker = await _broker()
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)

    broker.stop()
    lost = await troubles.first("The connection to 127.0.0.1 was lost.")
    not_answering = await troubles.first("No answer from 127.0.0.1.")
    assert integration.status == Status.CONNECTING
    assert integration.trouble == not_answering
    assert not_answering.since == lost.since
    assert (lost.code, not_answering.code) == (TroubleCode.LOST, TroubleCode.NO_ANSWER)

    await integration.deactivate_and_wait()
    assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)


@both_kinds
async def test_a_connection_that_comes_back_ends_the_trouble(
    kind: str, troubles: RecordedTroubles
) -> None:
    broker = await _broker()
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)

    broker.answers.clear()
    broker.drop_connections()
    await troubles.first("The connection to 127.0.0.1 was lost.")
    await _until(broker.has_connections)
    broker.drop_connections()  # this one before its answer
    await troubles.first("127.0.0.1 did not answer as an MQTT broker does.")

    broker.answers.set()
    await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
@pytest.mark.parametrize(
    ("answer", "code", "reason"),
    [
        (
            NOT_AUTHORISED,
            TroubleCode.WRONG_LOGIN,
            "The MQTT broker at 127.0.0.1 did not accept the user name or password.",
        ),
        (
            BAD_LOGIN,
            TroubleCode.WRONG_LOGIN,
            "The MQTT broker at 127.0.0.1 did not accept the user name or password.",
        ),
        (
            SERVER_UNAVAILABLE,
            TroubleCode.REFUSED,
            "The MQTT broker at 127.0.0.1 refused the connection.",
        ),
    ],
)
async def test_a_refusal_stays_the_reason(
    kind: str,
    answer: int,
    code: TroubleCode,
    reason: str,
    troubles: RecordedTroubles,
) -> None:
    """Also once the broker has closed the connection it refused."""
    broker = await _broker(answer)
    integration = _integration(kind, broker.port)
    await integration.activate()
    first = await troubles.first(reason)
    assert first.code == code

    broker.drop_connections()
    await asyncio.sleep(0.05)
    assert integration.trouble == first
    assert integration.status == Status.CONNECTING
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_something_that_is_no_mqtt_broker(
    kind: str, troubles: RecordedTroubles
) -> None:
    broker = await _broker()
    broker.answers.clear()
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(broker.has_connections)
    broker.drop_connections()
    trouble = await troubles.first("127.0.0.1 did not answer as an MQTT broker does.")
    assert trouble.code == TroubleCode.NOT_THIS_SERVICE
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
    integration._failed(TroubleCode.NO_ANSWER, "No answer from 127.0.0.1")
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
    ("error", "code", "reason"),
    [
        (
            OutputNotReady(SECRET_ERROR, told=SECRET_ERROR),
            TroubleCode.UNKNOWN_HOST,
            "127.0.0.1 was not found in the network.",
        ),
        (
            RuntimeError(SECRET_ERROR),
            TroubleCode.OTHER,
            "LedFx could not connect to 127.0.0.1.",
        ),
    ],
)
async def test_qlc_gives_up_when_the_address_is_not_found(
    error: Exception, code: TroubleCode, reason: str
) -> None:
    integration = _integration("qlc")
    with patch("ledfx.integrations.qlc.look_up", AsyncMock(side_effect=error)):
        assert await _after_connecting(integration) == reason
    assert _code(integration) == code
    assert integration.status == Status.DISCONNECTED
    await integration.deactivate()


@pytest.mark.parametrize(
    ("error", "code", "reason"),
    [
        (
            aiohttp.ClientConnectorError(MagicMock(), OSError(SECRET_ERROR)),
            TroubleCode.NO_ANSWER,
            "No answer from 127.0.0.1.",
        ),
        (
            aiohttp.ServerTimeoutError(SECRET_ERROR),
            TroubleCode.NO_ANSWER,
            "No answer from 127.0.0.1.",
        ),
        (
            aiohttp.WSServerHandshakeError(MagicMock(), (), message=SECRET_ERROR),
            TroubleCode.NOT_THIS_SERVICE,
            "127.0.0.1 did not answer as QLC+ does.",
        ),
        (
            aiohttp.ServerDisconnectedError(SECRET_ERROR),
            TroubleCode.NOT_THIS_SERVICE,
            "127.0.0.1 did not answer as QLC+ does.",
        ),
        (
            aiohttp.TooManyRedirects(MagicMock(), (), message=SECRET_ERROR),
            TroubleCode.NOT_THIS_SERVICE,
            "127.0.0.1 did not answer as QLC+ does.",
        ),
    ],
)
async def test_qlc_tries_again_after_a_failure(
    error: aiohttp.ClientError, code: TroubleCode, reason: str
) -> None:
    integration = _integration("qlc")
    address = IPv4Address("127.0.0.1")
    with (
        serves_console,
        patch("ledfx.integrations.qlc.look_up", AsyncMock(return_value=address)),
        patch("aiohttp.ClientSession.ws_connect", AsyncMock(side_effect=error)),
    ):
        assert await _after_connecting(integration) == reason
        assert _code(integration) == code
        assert integration.status == Status.CONNECTING
        await integration.deactivate()
    assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)


@pytest.mark.parametrize(
    "error", [RuntimeError("late"), OutputNotReady("late"), NotAHostName("late")]
)
async def test_a_failure_of_an_older_activation_does_not_count(
    error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switched off and on while its first look-up runs, which then fails."""
    first_fails = asyncio.Event()

    async def first_one_fails(*_: object) -> IPv4Address:
        if look_up.await_count > 1:
            return IPv4Address("127.0.0.1")
        await first_fails.wait()
        raise error

    look_up = AsyncMock(side_effect=first_one_fails)
    async with StandInQlc() as qlc:
        integration = _integration("qlc", port=qlc.port)
        monkeypatch.setattr("ledfx.integrations.qlc.look_up", look_up)
        await integration.activate()
        await _until(lambda: look_up.await_count == 1)
        await integration.deactivate()
        await integration.activate()
        await _until(lambda: integration.status == Status.CONNECTED)

        first_fails.set()
        await asyncio.sleep(0.01)
        assert (integration.status, integration.trouble) == (Status.CONNECTED, None)
        await integration.deactivate()


every_kind = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass", "qlc"])
# What may be the host may be a part of the login too.
NOT_USABLE = str(ADDRESS_NOT_USABLE)


@every_kind
@pytest.mark.parametrize("host", ["broker..local", "a" * 70])
async def test_a_host_that_can_not_exist(kind: str, host: str) -> None:
    integration = _integration(kind, host=host)
    assert await _after_connecting(integration) == f"{host} is not the name of a host."
    assert _code(integration) == TroubleCode.UNKNOWN_HOST
    assert integration.status == Status.DISCONNECTED
    await integration.deactivate_and_wait()


@every_kind
@pytest.mark.parametrize(
    ("address", "host", "no_answer", "lost"),
    [
        (
            address,
            "broker",
            "No answer from broker.",
            "The connection to broker was lost.",
        )
        for address in ("mqtt://someone:hunter2@broker", "someone:hunter2@broker")
    ]
    + [("someone:hun/ter2@broker", None, NOT_USABLE, NOT_USABLE)],
)
async def test_a_login_in_the_address_is_not_shown(
    kind: str,
    address: str,
    host: str | None,
    no_answer: str,
    lost: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    integration = _integration(kind, host=address)
    refused = aiohttp.ClientConnectorError(MagicMock(), OSError())
    localhost = AsyncMock(return_value=IPv4Address("127.0.0.1"))
    with (
        patch("socket.create_connection", side_effect=OSError),
        patch("ledfx.integrations.qlc.look_up", localhost),
        patch("aiohttp.ClientSession.get", side_effect=refused),
    ):
        assert await _after_connecting(integration) == no_answer
        integration._show_connected(True)
        integration._show_connected(False)
        assert _reason(integration) == lost
        await integration.deactivate_and_wait()
    assert integration.address == host
    assert "ter2" not in caplog.text


@pytest.mark.parametrize("found_at_first", [False, True])
@pytest.mark.parametrize(
    ("address", "reason"),
    [
        ("someone:hunter2@broker", "broker was not found in the network."),
        ("mqtt://someone:hunter2@broker", "broker was not found in the network."),
        ("someone:hun/ter2@broker", NOT_USABLE),
    ],
)
async def test_a_login_is_not_shown_when_the_look_up_of_qlc_fails(
    address: str,
    reason: str,
    found_at_first: bool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """At the first attempt, and at one after it."""
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr("ledfx.integrations.qlc.RETRY_AFTER", 0.01)
    integration = _integration("qlc", host=address)
    localhost = [(socket.AF_INET, socket.SOCK_DGRAM, 0, "", ("127.0.0.1", 0))]
    not_found = OSError("Name or service not known")
    answers = AsyncMock(
        side_effect=itertools.chain(
            [localhost] if found_at_first else [], itertools.repeat(not_found)
        )
    )
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", answers)
    with patch("aiohttp.ClientSession.get", side_effect=TimeoutError):
        await integration.activate()
        await _until(lambda: _code(integration) == TroubleCode.UNKNOWN_HOST)
        await asyncio.sleep(0.05)
        trouble = integration.trouble
        await integration.deactivate_and_wait()
    assert trouble is not None and trouble.reason == reason
    assert "ter2" not in repr(trouble)
    assert "ter2" not in caplog.text


async def test_a_login_is_not_logged_when_qlc_is_not_found(
    caplog: pytest.LogCaptureFixture,
) -> None:
    address = "someone:hunter2@broker"
    integration = _integration("qlc", host=address)
    not_found = OutputNotReady(f"{address} did not resolve", told=address)
    with patch("ledfx.integrations.qlc.look_up", AsyncMock(side_effect=not_found)):
        reason = await _after_connecting(integration)
    assert reason == "broker was not found in the network."
    assert "the address of broker could not be found" in caplog.text
    assert "hunter2" not in caplog.text
    await integration.deactivate()


async def test_a_login_is_not_logged_when_the_clean_up_reaches_no_broker(
    caplog: pytest.LogCaptureFixture,
) -> None:
    integration = _integration("mqtt_hass", host="someone:hunter2@broker")
    assert isinstance(integration, MQTT_HASS)
    integration._mqtt.has_connected = True
    not_reached = AsyncMock(return_value=None)
    with patch.object(integration._mqtt, "connect_to_publish", not_reached):
        await integration.on_delete()
    assert "Could not reach the MQTT broker at broker to" in caplog.text
    assert "hunter2" not in caplog.text


@both_kinds
@pytest.mark.parametrize(
    ("username", "password"), [("me\ud83c", "hunter2"), ("me", "hunter2\ud83c")]
)
async def test_a_login_that_can_not_be_sent_is_not_the_hosts_fault(
    kind: str, username: str, password: str
) -> None:
    ledfx = _integration(kind)._ledfx
    settings = {"ip_address": "127.0.0.1", "username": username, "password": password}
    integration = (
        MQTT(ledfx, MQTT.Config(topic="ledfx", **settings), False, {})
        if kind == "mqtt"
        else MQTT_HASS(ledfx, MQTT_HASS.Config(**settings), False, {})
    )
    reason = await _after_connecting(integration)
    assert reason == "LedFx could not connect to 127.0.0.1."
    await integration.deactivate_and_wait()


@both_kinds
@pytest.mark.parametrize(
    ("failing", "error", "reason"),
    [
        ("socket.create_connection", OSError, "No answer from 127.0.0.1."),
        (
            "paho.mqtt.client.Client.connect_async",
            ValueError,
            "LedFx could not connect to 127.0.0.1.",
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
