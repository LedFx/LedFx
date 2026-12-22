"""The status of an MQTT integration follows its connection to the broker:
connected once the broker accepts it, connecting while paho tries again.
paho's own client talks to a stand-in broker on loopback."""

import asyncio
from collections.abc import AsyncIterator, Callable

import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.integrations import Status
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loopback_broker import NOT_AUTHORISED, LoopbackBroker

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


def _integration(kind: str, broker: LoopbackBroker) -> MQTT | MQTT_HASS:
    """Switched off."""
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    ledfx.scenes.last_activated.return_value = None
    if kind == "mqtt":
        mqtt = MQTT.Config(topic="ledfx", ip_address="127.0.0.1", port=broker.port)
        return MQTT(ledfx, mqtt, False, {})
    hass = MQTT_HASS.Config(ip_address="127.0.0.1", port=broker.port)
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
async def test_refused_is_not_connected(
    kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    broker = LoopbackBroker(answer=NOT_AUTHORISED)
    await broker.start()
    integration = _integration(kind, broker)
    await integration.activate()
    await _until(lambda: "refused the connection" in caplog.text)
    assert integration.status == Status.CONNECTING
    await integration.deactivate_and_wait()
    broker.stop()