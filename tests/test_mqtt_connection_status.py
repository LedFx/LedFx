"""The status of an MQTT integration follows its connection to the broker:
connected once the broker accepts it, connecting while paho tries again. And
what becomes of the clean-up in Home Assistant when that connection fails.
paho's own client talks to a stand-in broker on loopback."""

import asyncio
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, cast

import paho.mqtt.client as mqtt
import pytest

import ledfx.integrations.mqtt as mqtt_module
import ledfx.integrations.mqtt_hass as hass_module
from ledfx.integrations import IntegrationManager, Status
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.trouble import TroubleCode
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.loopback_broker import NOT_AUTHORISED, LoopbackBroker

if TYPE_CHECKING:
    from paho.mqtt.client import SocketLike  # paho declares it for checkers only

both_kinds = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])


@pytest.fixture(autouse=True)
def no_lookup_of_this_machines_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")


@pytest.fixture
async def broker() -> AsyncIterator[LoopbackBroker]:
    broker = LoopbackBroker()
    await broker.start()
    yield broker
    broker.stop()


def _integration(
    kind: str, broker: LoopbackBroker, topic: str = "homeassistant"
) -> MQTT | MQTT_HASS:
    """Switched off."""
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    ledfx.scenes.last_activated.return_value = None
    if kind == "mqtt":
        mqtt = MQTT.Config(topic="ledfx", ip_address="127.0.0.1", port=broker.port)
        return MQTT(ledfx, mqtt, False, {})
    hass = MQTT_HASS.Config(topic=topic, ip_address="127.0.0.1", port=broker.port)
    return MQTT_HASS(ledfx, hass, False, {})


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


async def _until_status(integration: MQTT | MQTT_HASS, status: Status) -> None:
    await _until(lambda: integration.status == status)


@both_kinds
async def test_connected_once_the_broker_accepts(
    kind: str, broker: LoopbackBroker
) -> None:
    integration = _integration(kind, broker)
    broker.answers.clear()
    await integration.activate()
    await asyncio.sleep(0.05)
    assert integration.status == Status.CONNECTING

    broker.answers.set()
    await _until_status(integration, Status.CONNECTED)

    await integration.deactivate_and_wait()
    assert integration.status == Status.DISCONNECTED


@both_kinds
async def test_a_lost_connection_shows_until_it_is_back(
    kind: str, broker: LoopbackBroker
) -> None:
    integration = _integration(kind, broker)
    await integration.activate()
    await _until_status(integration, Status.CONNECTED)

    broker.answers.clear()
    broker.drop_connections()
    await _until_status(integration, Status.CONNECTING)

    broker.answers.set()
    await _until_status(integration, Status.CONNECTED)
    await integration.deactivate_and_wait()


@both_kinds
async def test_refused_is_not_connected(kind: str) -> None:
    broker = LoopbackBroker(answer=NOT_AUTHORISED)
    await broker.start()
    integration = _integration(kind, broker)
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    assert integration.trouble is not None
    assert integration.trouble.code is TroubleCode.WRONG_LOGIN
    assert integration.status == Status.CONNECTING
    await integration.deactivate_and_wait()
    broker.stop()


async def _delete(broker: LoopbackBroker) -> None:
    """Delete a Home Assistant integration that has been connected."""
    integration = _integration("mqtt_hass", broker)
    await integration.activate()
    await _until_status(integration, Status.CONNECTED)
    await integration.deactivate_and_wait()
    broker.published_topics.clear()
    await integration.on_delete()


async def test_a_clean_up_that_the_broker_confirms(
    broker: LoopbackBroker, caplog: pytest.LogCaptureFixture
) -> None:
    await _delete(broker)
    assert "homeassistant/switch/ledfxplay/config" in broker.published_topics
    assert logged(caplog, hass_module.__name__) == []


async def test_a_clean_up_that_the_broker_does_not_confirm_names_what_is_left(
    broker: LoopbackBroker,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(mqtt_module, "CONFIRM_TIMEOUT", 0.3)
    broker.confirms = False
    await _delete(broker)
    [warning] = logged(caplog, hass_module.__name__)
    for named in ("127.0.0.1", "light/ledfxscene", "number/ledfxtransitiontime"):
        assert named in warning.getMessage()


@pytest.mark.parametrize("waits_for", ["the connection", "the confirmation"])
async def test_a_clean_up_that_is_cancelled_leaves_no_client(
    broker: LoopbackBroker, waits_for: str
) -> None:
    """As LedFx does with every task when it stops."""
    integration = _integration("mqtt_hass", broker)
    integration._mqtt.has_connected = True
    broker.confirms = False
    if waits_for == "the connection":
        broker.answers.clear()
        waits = broker.has_connections
    else:

        def waits() -> bool:
            return bool(broker.published_topics)

    deleting = asyncio.create_task(integration.on_delete())
    await _until(waits)

    deleting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await deleting

    assert integration._mqtt._current is None
    broker.answers.set()
    await _until(lambda: not broker.has_connections())


async def test_a_clean_up_that_cannot_be_published_leaves_no_client(
    broker: LoopbackBroker,
) -> None:
    """paho refuses to publish to a topic with a wildcard in it."""
    integration = _integration("mqtt_hass", broker, topic="home/+")
    integration._mqtt.has_connected = True

    with pytest.raises(ValueError, match="wildcards"):
        await integration.on_delete()

    assert integration._mqtt._current is None
    await _until(lambda: not broker.has_connections())


async def test_a_stopped_client_sends_nothing_more(
    broker: LoopbackBroker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may be opening a connection as it stops, with a clean-up that the
    broker has not confirmed. Sent then, that would take away what a new
    integration has announced."""
    monkeypatch.setattr(mqtt_module, "CONFIRM_TIMEOUT", 2)  # paho waits one first
    integration = _integration("mqtt_hass", broker)
    integration._mqtt.has_connected = True
    opening, may_open = threading.Event(), threading.Event()
    open_connection = socket.create_connection

    def open_later(
        address: tuple[str, int], timeout: float, source_address: tuple[str, int]
    ) -> socket.socket:
        if broker.connections_seen:
            opening.set()
            may_open.wait(5)
        return open_connection(address, timeout, source_address)

    monkeypatch.setattr(socket, "create_connection", open_later)
    broker.drops_at_message = 1
    deleting = asyncio.create_task(integration.on_delete())
    await _until(opening.is_set)
    broker.published_topics.clear()
    await _until(lambda: integration._mqtt._current is None)
    await asyncio.sleep(0.05)  # it is told so on a thread of its own

    may_open.set()
    await _until(lambda: broker.connections_seen == 2)
    await _until(lambda: not broker.has_connections())
    await deleting

    assert broker.published_topics == []


async def test_one_with_a_stored_wildcard_is_deleted_without_an_error(
    broker: LoopbackBroker,
) -> None:
    entry = {
        "id": "int_st0red0000",
        "type": "mqtt_hass",
        "active": True,
        "config": {"topic": "home/#", "ip_address": "127.0.0.1", "port": broker.port},
    }
    ledfx = fake_ledfx({"integrations": [entry]})
    ledfx.loop = asyncio.get_running_loop()
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    ledfx.scenes.last_activated.return_value = None
    manager = ledfx.integrations = IntegrationManager(ledfx)
    manager.create_from_config(ledfx.config.integrations)
    await manager.activate_integrations()
    await asyncio.sleep(0.2)  # as long as connecting takes here

    await manager.remove("int_st0red0000")

    assert manager.get("int_st0red0000") is None
    assert broker.connections_seen == 0


def test_hanging_up_a_connection_that_has_ended_already() -> None:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    with socket.socket() as not_connected:  # shutdown() raises OSError
        mqtt_module._hang_up(client, None, cast("SocketLike", not_connected))


async def test_a_clean_up_is_sent_again_after_a_lost_connection(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The broker accepts it, and is gone before the messages arrive."""

    def wait(client: mqtt.Client) -> None:
        time.sleep(0.1)  # paho's own wait is a second

    monkeypatch.setattr(mqtt.Client, "_reconnect_wait", wait)
    broker = LoopbackBroker()
    await broker.start()
    integration = _integration("mqtt_hass", broker)
    assert isinstance(integration, MQTT_HASS)
    integration._mqtt.has_connected = True
    broker.drops_at_message = 1
    await integration.on_delete()
    assert broker.connections_seen == 2
    assert "homeassistant/light/ledfxscene/config" in broker.published_topics
    assert "homeassistant/switch/ledfxplay/state" in broker.published_topics
    assert logged(caplog, hass_module.__name__) == []
    broker.stop()
