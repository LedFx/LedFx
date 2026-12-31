"""The MQTT integrations stop their paho client when they stop, and keep
one set of event listeners however often paho reconnects (#2183)."""

import asyncio
import logging
import socket
import threading
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, cast

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.client import (
    MQTT_CLEAN_START_FIRST_ONLY,
    CallbackAPIVersion,
    CallbackOnPublish_v2,
    CleanStartOption,
    ConnectFlags,
    DisconnectFlags,
    MQTTMessageInfo,
    PayloadType,
)
from paho.mqtt.enums import MQTTErrorCode
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from typing_extensions import override

import ledfx.integrations.mqtt as mqtt_module
import ledfx.integrations.mqtt_hass as hass_module
from ledfx.configuration.fields import VirtualId
from ledfx.errors import NotFound
from ledfx.events import Event
from ledfx.ids import IdKind, new_id
from ledfx.integrations import IntegrationManager, Status
from ledfx.integrations.mqtt import MQTT, Message, MqttClient
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.messages import Told
from ledfx.utils import get_primary_ip
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.sentences import key_of
from tests.test_utilities.virtuals_core import add_virtual, install_virtuals

if TYPE_CHECKING:
    from paho.mqtt.client import SocketLike  # paho declares it for checkers only

# What a broker answers to CONNECT.
ACCEPTED = ReasonCode(PacketTypes.CONNACK, "Success")
NOT_AUTHORISED = ReasonCode(PacketTypes.CONNACK, "Not authorized")
NEW_SESSION = ConnectFlags(session_present=False)
# What paho reports when a connection ends without a DISCONNECT packet.
LOST = ReasonCode(PacketTypes.DISCONNECT, "Unspecified error")
NOT_FROM_THE_BROKER = DisconnectFlags(is_disconnect_packet_from_server=False)


class SocketLeftOpen:
    """A socket paho finished opening after disconnect() was called."""

    def __init__(self) -> None:
        self.closed = False

    def recv(self, buffer_size: int) -> bytes:
        return b""

    def send(self, buffer: bytes | bytearray) -> int:
        return len(buffer)

    def close(self) -> None:
        self.closed = True

    def fileno(self) -> int:
        return -1

    def setblocking(self, flag: bool) -> None:
        pass


class RecordingClient(mqtt.Client):
    """paho's client, kept off the network: it records what LedFx asks of
    it, and the thread that stops its network thread."""

    def __init__(
        self, callback_api_version: CallbackAPIVersion = CallbackAPIVersion.VERSION1
    ) -> None:
        super().__init__(callback_api_version)
        self.calls: list[str] = []
        self.published: list[str] = []
        self.reported_a_connection = False
        self.stopped_on_thread: int | None = None
        self.stopped_on_a_daemon_thread: bool | None = None
        self.stopped = threading.Event()
        # Cleared, loop_stop waits as if paho's thread were mid-attempt.
        self.stop_may_finish = threading.Event()
        self.stop_may_finish.set()
        self.socket_opened_meanwhile: SocketLeftOpen | None = None
        made_clients.append(self)

    @override
    def socket(self) -> "SocketLike | None":
        return self.socket_opened_meanwhile

    @override
    def is_connected(self) -> bool:
        return self.reported_a_connection

    @override
    def connect_async(
        self,
        host: str,
        port: int = 1883,
        keepalive: int = 60,
        bind_address: str = "",
        bind_port: int = 0,
        clean_start: CleanStartOption = MQTT_CLEAN_START_FIRST_ONLY,
        properties: Properties | None = None,
    ) -> None:
        self.calls.append("connect_async")

    @override
    def loop_start(self) -> MQTTErrorCode:
        self.calls.append("loop_start")
        return MQTTErrorCode.MQTT_ERR_SUCCESS

    @override
    def disconnect(
        self,
        reasoncode: ReasonCode | None = None,
        properties: Properties | None = None,
    ) -> MQTTErrorCode:
        self.calls.append("disconnect")
        return super().disconnect(reasoncode, properties)

    @override
    def publish(
        self,
        topic: str,
        payload: PayloadType = None,
        qos: int = 0,
        retain: bool = False,
        properties: Properties | None = None,
    ) -> MQTTMessageInfo:
        self.published.append(topic)
        if retain and payload:
            kept_by_the_broker[topic] = payload
        elif retain:
            kept_by_the_broker.pop(topic, None)
        message = super().publish(topic, payload, qos, retain, properties)
        if qos and self.on_publish is not None:  # the broker confirms it
            puback = PacketTypes.PUBACK
            cast(CallbackOnPublish_v2, self.on_publish)(
                self, None, message.mid, ReasonCode(puback), Properties(puback)
            )
        return message

    @override
    def loop_stop(self) -> MQTTErrorCode:
        assert self.stop_may_finish.wait(timeout=5), "the test never let it stop"
        self.calls.append("loop_stop")
        self.stopped_on_thread = threading.get_ident()
        self.stopped_on_a_daemon_thread = threading.current_thread().daemon
        self.stopped.set()
        return super().loop_stop()


made_clients: list[RecordingClient] = []
# What the broker keeps for later subscribers, by topic: the last retained
# message, until an empty one.
kept_by_the_broker: dict[str, PayloadType] = {}


class ListenerCount:
    """Counts the event listeners added and not yet removed."""

    def __init__(self) -> None:
        self.live = 0

    def add_listener(
        self, callback: Callable[[Event], None], *args: object, **kwargs: object
    ) -> Callable[[], None]:
        self.live += 1
        return self.remove_one

    def remove_one(self) -> None:
        self.live -= 1


@pytest.fixture(autouse=True)
def recording_clients(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(mqtt, "Client", RecordingClient)
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")
    # Answer Home Assistant's "online" without a wait.
    monkeypatch.setattr(hass_module, "answer_delay", lambda: 0.0)
    made_clients.clear()
    kept_by_the_broker.clear()
    yield


def _hass(listeners: ListenerCount) -> MQTT_HASS:
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events.add_listener.side_effect = listeners.add_listener
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    ledfx.scenes.last_activated.return_value = None
    return MQTT_HASS(ledfx, MQTT_HASS.Config(name="ha"), False, {})


def _mqtt() -> MQTT:
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    return MQTT(ledfx, MQTT.Config(name="mqtt", topic="ledfx"), False, {})


def _integration(kind: str) -> MQTT_HASS | MQTT:
    if kind == "mqtt_hass":
        return _hass(ListenerCount())
    return _mqtt()


class Managed:
    """A core whose IntegrationManager holds one MQTT integration, switched
    off: deletion and activation go through the manager, as the API's do."""

    def __init__(self, kind: str, listeners: ListenerCount) -> None:
        self.id = new_id(IdKind.INTEGRATION, taken=())
        core = fake_ledfx(
            {
                "integrations": [
                    {
                        "id": self.id,
                        "type": kind,
                        "config": {"name": kind, "topic": "homeassistant"},
                    }
                ]
            }
        )
        self.core = core
        core.loop = asyncio.get_running_loop()
        core.scenes.names.return_value = list[str]()  # published as JSON
        core.scenes.last_activated.return_value = None
        self.manager = IntegrationManager(core)
        core.integrations = self.manager
        self.manager.create_from_config(core.config.integrations)
        # After the manager's own shutdown listener: count only the
        # integration's.
        core.events.add_listener.side_effect = listeners.add_listener
        integration = self.manager.get(self.id)
        assert isinstance(integration, MQTT_HASS | MQTT)
        self.integration = integration

    async def activate(self) -> RecordingClient:
        await self.manager.set_active(self.id, True)
        return await _wait_for_client_number(len(made_clients) + 1)

    async def remove(self) -> None:
        await self.manager.remove(self.id)


def _the_only_client() -> RecordingClient:
    assert len(made_clients) == 1
    return made_clients[0]


async def _wait_for_the_client() -> RecordingClient:
    """activate() starts connect() as a task of its own."""
    for _ in range(100):
        if made_clients:
            return _the_only_client()
        await asyncio.sleep(0.01)
    raise AssertionError("the integration never connected")


async def _wait_for_client_number(number: int) -> RecordingClient:
    for _ in range(100):
        if len(made_clients) >= number:
            return made_clients[number - 1]
        await asyncio.sleep(0.01)
    raise AssertionError(f"only {len(made_clients)} clients were made")


async def _wait_until_stopped(client: RecordingClient) -> None:
    for _ in range(100):
        if client.stopped.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"the client was never stopped: {client.calls}")


def _every_client_stopped() -> bool:
    return all(client.stopped.is_set() for client in made_clients)


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


async def _paho_reports_a_connection(
    integration: MQTT_HASS | MQTT, client: RecordingClient
) -> None:
    """As paho's network thread does, then let the loop take the hand-off."""
    _report_connection(integration, client)
    await asyncio.sleep(0)


def _report_connection(integration: MQTT_HASS | MQTT, client: RecordingClient) -> None:
    """Call the on_connect that connect() gave the client, as paho's network
    thread does."""
    assert client.on_connect == integration._mqtt.on_connect
    client.reported_a_connection = True
    integration._mqtt.on_connect(client, None, NEW_SESSION, ACCEPTED, None)


class Heard:
    """What an MqttClient told its integration."""

    def __init__(self) -> None:
        self.connected: list[mqtt.Client] = []
        self.messages: list[mqtt.MQTTMessage] = []
        self.shown: list[bool] = []
        self.failures: list[Told] = []

    def connection(self, client: mqtt.Client) -> None:
        self.connected.append(client)

    def message(self, client: mqtt.Client, message: mqtt.MQTTMessage) -> None:
        self.messages.append(message)


def _owner() -> tuple[MqttClient, Heard]:
    """An MqttClient, and what its integration heard from it."""
    heard = Heard()
    owner = MqttClient(
        asyncio.get_running_loop(),
        heard.connection,
        heard.message,
        heard.shown.append,
        lambda _code, reason: heard.failures.append(reason),
    )
    return owner, heard


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_deactivating_stops_the_client_off_the_loop(kind: str) -> None:
    integration = _integration(kind)
    await integration.activate()
    client = await _wait_for_the_client()

    await integration.deactivate()
    await _wait_until_stopped(client)

    assert client.calls[-2:] == ["disconnect", "loop_stop"]
    # loop_stop joins paho's thread: never on the loop.
    assert client.stopped_on_thread != threading.get_ident()


async def test_stopping_does_not_hold_up_exit() -> None:
    """LedFx's exit waits for the executor's work: a client stuck in a
    connection attempt stops on a daemon thread instead."""
    owner, _ = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")

    await owner.stop()

    assert _the_only_client().stopped_on_a_daemon_thread is True


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_deleting_stops_the_client(kind: str) -> None:
    managed = Managed(kind, ListenerCount())
    client = await managed.activate()

    await managed.remove()

    assert client.calls[-2:] == ["disconnect", "loop_stop"]
    assert _every_client_stopped()


async def test_connecting_again_stops_the_previous_client() -> None:
    integration = _mqtt()
    await integration.connect()
    await integration.connect()

    first = made_clients[0]
    second = made_clients[1]
    assert first.calls[-2:] == ["disconnect", "loop_stop"]
    assert "loop_stop" not in second.calls


async def test_a_reconnect_keeps_one_set_of_listeners() -> None:
    listeners = ListenerCount()
    integration = _hass(listeners)
    await integration.connect()
    client = _the_only_client()

    # paho reconnects on its own after a dropped connection, and calls
    # on_connect each time.
    await _paho_reports_a_connection(integration, client)
    one_set = listeners.live
    published_once = list(client.published)
    await _paho_reports_a_connection(integration, client)

    # The last thing it publishes: it got to its end, both times.
    assert published_once[-1] == "homeassistant/sensor/ledfxpixelsensor/state"
    assert client.published == published_once * 2
    assert one_set > 0
    assert listeners.live == one_set


async def _paho_reports_a_message(
    integration: MQTT_HASS, client: RecordingClient, topic: str, payload: bytes
) -> None:
    """As paho's network thread does, then let the loop take the hand-off."""
    integration._mqtt.on_message(client, None, mqtt_message(topic, payload))
    await asyncio.sleep(0)


async def test_a_start_of_home_assistant_is_answered_as_a_connection_is() -> None:
    """The broker keeps no announcement for it, so it knows none of LedFx's
    entities. One set of listeners stays."""
    listeners = ListenerCount()
    integration = _hass(listeners)
    await integration.connect()
    client = _the_only_client()
    await _paho_reports_a_connection(integration, client)
    announcement = list(client.published)
    one_set = listeners.live

    await _paho_reports_a_message(
        integration, client, "homeassistant/status", b"online"
    )
    await asyncio.sleep(0.001)  # the answer's wait, which is none here

    assert client.published == announcement * 2
    assert listeners.live == one_set


async def test_a_start_while_the_connection_is_answered_comes_after_it() -> None:
    """Home Assistant and LedFx start together: two whole announcements."""
    integration = _hass(ListenerCount())
    await integration.connect()
    client = _the_only_client()
    _report_connection(integration, client)
    await _paho_reports_a_message(
        integration, client, "homeassistant/status", b"online"
    )
    await asyncio.sleep(0.001)  # the answer's wait, which is none here
    half = len(client.published) // 2
    assert client.published[half - 1] == "homeassistant/sensor/ledfxpixelsensor/state"
    assert client.published == client.published[:half] * 2


async def test_stopping_cancels_an_answer_still_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hass_module, "answer_delay", lambda: 0.05)
    integration = _hass(ListenerCount())
    await integration.connect()
    client = _the_only_client()
    await _paho_reports_a_connection(integration, client)
    announcement = list(client.published)
    await _paho_reports_a_message(
        integration, client, "homeassistant/status", b"online"
    )

    await integration.disconnect()
    await asyncio.sleep(0.1)

    assert client.published == announcement


async def test_connecting_again_cancels_an_answer_still_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer would go through the client that connect() stopped."""
    monkeypatch.setattr(hass_module, "answer_delay", lambda: 0.05)
    integration = _hass(ListenerCount())
    await integration.connect()
    client = _the_only_client()
    await _paho_reports_a_connection(integration, client)
    announcement = list(client.published)
    await _paho_reports_a_message(
        integration, client, "homeassistant/status", b"online"
    )

    await integration.connect()
    await asyncio.sleep(0.1)

    assert client.published == announcement


async def test_a_new_connection_answers_for_an_answer_still_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """paho reconnected: the connection announces everything already."""
    monkeypatch.setattr(hass_module, "answer_delay", lambda: 0.05)
    integration = _hass(ListenerCount())
    await integration.connect()
    client = _the_only_client()
    await _paho_reports_a_connection(integration, client)
    announcement = list(client.published)
    await _paho_reports_a_message(
        integration, client, "homeassistant/status", b"online"
    )

    await _paho_reports_a_connection(integration, client)
    await asyncio.sleep(0.1)

    assert client.published == announcement * 2


async def test_disconnecting_removes_the_listeners() -> None:
    listeners = ListenerCount()
    integration = _hass(listeners)
    await integration.connect()
    client = _the_only_client()
    await _paho_reports_a_connection(integration, client)

    await integration.disconnect()

    assert listeners.live == 0


async def test_a_late_connect_from_a_stopped_client_is_ignored() -> None:
    listeners = ListenerCount()
    integration = _hass(listeners)
    await integration.connect()
    client = _the_only_client()

    # paho reports the connection just before the disconnect, and the loop
    # takes the hand-off only once the client has stopped.
    _report_connection(integration, client)
    await integration.disconnect()
    await asyncio.sleep(0)

    assert listeners.live == 0


async def test_only_the_current_clients_messages_are_handled() -> None:
    owner, heard = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")
    stopped_client = _the_only_client()
    await owner.connect("192.0.2.1", 1883, "", "")
    current_client = made_clients[1]

    # paho calls the owner's on_message on each client's network thread.
    owner.on_message(stopped_client, None, mqtt_message("ledfx/late", b"party"))
    owner.on_message(current_client, None, mqtt_message("ledfx/now", b"party"))
    await asyncio.sleep(0)

    assert [message.topic for message in heard.messages] == ["ledfx/now"]
    await owner.stop()


async def test_deleting_an_active_integration_clears_home_assistant() -> None:
    listeners = ListenerCount()
    managed = Managed("mqtt_hass", listeners)
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    # The broker accepts the connection made only to clean up.
    _report_connection(managed.integration, cleanup_client)
    await removing

    assert client.calls[-2:] == ["disconnect", "loop_stop"]
    assert "homeassistant/switch/ledfxplay/config" in cleanup_client.published
    await _until(_every_client_stopped)  # one stops in the background
    assert listeners.live == 0


async def test_deleting_the_integration_leaves_nothing_on_the_broker() -> None:
    managed = Managed("mqtt_hass", ListenerCount())
    install_virtuals(managed.core)
    add_virtual(managed.core, "shelf", "Shelf", [])
    client = await managed.activate()
    integration = managed.integration
    assert isinstance(integration, MQTT_HASS)
    await _paho_reports_a_connection(integration, client)
    assert "homeassistant/switch/ledfxplay/state" in kept_by_the_broker
    assert "homeassistant/light/shelf/state" in kept_by_the_broker

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    _report_connection(integration, cleanup_client)
    await removing
    assert kept_by_the_broker == {}


async def test_deleting_the_integration_clears_a_virtual_deleted_meanwhile() -> None:
    """Deleted while the integration was off, so it heard nothing of it."""
    managed = Managed("mqtt_hass", ListenerCount())
    install_virtuals(managed.core)
    add_virtual(managed.core, "shelf", "Shelf", [])
    client = await managed.activate()
    integration = managed.integration
    await _paho_reports_a_connection(integration, client)
    await managed.manager.set_active(managed.id, False)
    await _wait_until_stopped(client)
    managed.core.virtuals.remove(VirtualId("shelf"))
    assert "homeassistant/light/shelf/state" in kept_by_the_broker

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    _report_connection(integration, cleanup_client)
    await removing
    assert kept_by_the_broker == {}


async def test_deleting_a_deactivated_integration_still_clears_home_assistant() -> None:
    listeners = ListenerCount()
    managed = Managed("mqtt_hass", listeners)
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)
    await managed.manager.set_active(managed.id, False)
    await _wait_until_stopped(client)

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    _report_connection(managed.integration, cleanup_client)
    await removing

    assert "homeassistant/light/ledfxscene/config" in cleanup_client.published
    assert "homeassistant/switch/ledfxplay/config" in cleanup_client.published
    await _wait_until_stopped(cleanup_client)  # it stops in the background
    assert cleanup_client.calls[-2:] == ["disconnect", "loop_stop"]
    # Only connected to clean up: nothing subscribed, no listeners added.
    assert listeners.live == 0


async def test_deleting_gives_up_on_a_broker_that_does_not_answer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(mqtt_module, "PUBLISH_CONNECT_TIMEOUT", 0.01)
    managed = Managed("mqtt_hass", ListenerCount())
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)

    await managed.remove()

    cleanup_client = made_clients[1]
    await _wait_until_stopped(cleanup_client)
    assert cleanup_client.published == []
    assert cleanup_client.calls[-2:] == ["disconnect", "loop_stop"]
    assert len(logged(caplog, hass_module.__name__)) == 1


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_deleted_before_it_began_to_connect_it_never_does(kind: str) -> None:
    managed = Managed(kind, ListenerCount())
    await managed.manager.set_active(managed.id, True)  # only schedules it
    await managed.remove()
    for _ in range(10):
        await asyncio.sleep(0)

    assert made_clients == []


async def test_deleting_an_integration_that_never_connected_connects_to_nothing() -> (
    None
):
    managed = Managed("mqtt_hass", ListenerCount())
    await managed.activate()  # the broker never accepts it

    await managed.remove()

    assert len(made_clients) == 1
    assert _every_client_stopped()


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_deactivating_reports_disconnected(kind: str) -> None:
    integration = _integration(kind)
    await integration.activate()
    client = await _wait_for_the_client()

    await integration.deactivate()
    await _wait_until_stopped(client)
    await _until(lambda: integration.status == Status.DISCONNECTED)


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_a_slow_disconnect_does_not_undo_a_newer_activation(kind: str) -> None:
    integration = _integration(kind)
    await integration.activate()
    first = await _wait_for_the_client()
    first.stop_may_finish.clear()  # paho's thread is slow to stop
    # deactivate's own disconnect, held so the test can wait for its end.
    old_disconnect = asyncio.create_task(integration.deactivate_and_wait())
    await _until(lambda: "disconnect" in first.calls)

    await integration.activate()
    await _wait_for_client_number(2)
    first.stop_may_finish.set()
    await old_disconnect

    assert integration.status == Status.CONNECTING


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_switching_on_as_the_disconnect_ends_still_shows_the_connection(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old client has stopped, and the switch-on comes before the
    disconnect sets its status."""
    integration = _integration(kind)
    await integration.activate()
    await _wait_for_the_client()
    stop = integration._mqtt.stop
    stopped = asyncio.Event()
    may_finish = asyncio.Event()

    async def stop_then_wait() -> bool:
        is_latest = await stop()
        stopped.set()
        await may_finish.wait()
        return is_latest

    monkeypatch.setattr(integration._mqtt, "stop", stop_then_wait)
    switching_off = asyncio.create_task(integration.deactivate_and_wait())
    await stopped.wait()

    await integration.activate()
    may_finish.set()
    await switching_off
    newer = await _wait_for_client_number(2)
    assert integration.status == Status.CONNECTING

    await _paho_reports_a_connection(integration, newer)
    assert integration.status == Status.CONNECTED
    await integration.deactivate_and_wait()


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_news_of_the_connection_does_not_undo_a_switch_off(kind: str) -> None:
    """paho's news can reach the loop after the switch-off, before the
    client stops."""
    integration = _integration(kind)
    await integration.activate()
    client = await _wait_for_the_client()

    client.stop_may_finish.clear()  # so that the test sees what comes between
    _report_connection(integration, client)
    await integration.deactivate()
    await _until(lambda: "disconnect" in client.calls)
    assert integration.status == Status.DISCONNECTING

    client.stop_may_finish.set()
    await _until(lambda: integration.status == Status.DISCONNECTED)


async def test_a_cleanup_wait_that_times_out_leaves_a_newer_client_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mqtt_module, "PUBLISH_CONNECT_TIMEOUT", 0.05)
    owner, heard = _owner()
    cleaning_up = asyncio.create_task(
        owner.connect_to_publish("192.0.2.1", 1883, "", "")
    )
    await _wait_for_client_number(1)

    # A newer activation replaces the clean-up client while it waits.
    await owner.connect("192.0.2.1", 1883, "", "")
    newer = made_clients[1]

    assert await cleaning_up is None
    assert "loop_stop" not in newer.calls
    # The newer client is still the one the integration hears of.
    owner.on_connect(newer, None, NEW_SESSION, ACCEPTED, None)
    await asyncio.sleep(0)
    assert heard.connected == [newer]
    await owner.stop()


async def test_a_start_superseded_by_a_newer_stop_starts_nothing() -> None:
    owner, _ = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")
    first = _the_only_client()
    first.stop_may_finish.clear()  # paho's thread is slow to stop

    reconnecting = asyncio.create_task(owner.connect("192.0.2.1", 1883, "", ""))
    await _until(lambda: "disconnect" in first.calls)
    # A deactivation now: nothing left to stop, so it finishes first.
    assert await owner.stop() is True
    first.stop_may_finish.set()
    await reconnecting

    assert len(made_clients) == 1
    assert _every_client_stopped()


async def test_clients_use_paho_2s_callbacks() -> None:
    owner, _ = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")

    assert _the_only_client().callback_api_version == CallbackAPIVersion.VERSION2
    await owner.stop()


@pytest.mark.parametrize(
    ("address", "name"),
    [
        ("192.0.2.1", "MQTT: 192.0.2.1"),
        ("mqtt://anna:s3cret@broker.local", "MQTT: broker.local"),
        ("anna:s3cret@broker.local", "MQTT: broker.local"),
        ("anna:s3cret", "MQTT"),
    ],
)
async def test_the_name_of_pahos_thread_keeps_to_a_plain_address(
    address: str, name: str
) -> None:
    owner, _ = _owner()
    await owner.connect(address, 1883, "", "")
    client = _the_only_client()
    names: list[str] = []

    def as_paho_connects() -> None:
        assert client.on_pre_connect is not None
        client.on_pre_connect(client, client.user_data_get())
        names.append(threading.current_thread().name)

    await asyncio.to_thread(as_paho_connects)
    assert names == [name]
    await owner.stop()


async def test_an_accepted_connection_is_handed_to_the_integration() -> None:
    owner, heard = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")
    client = _the_only_client()

    owner.on_connect(client, None, NEW_SESSION, ACCEPTED, None)
    await asyncio.sleep(0)

    assert heard.connected == [client]
    assert heard.shown == [True]
    assert owner.has_connected is True
    await owner.stop()


async def test_a_refused_connection_is_not_handed_to_the_integration(
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner, heard = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")
    client = _the_only_client()

    owner.on_connect(client, None, NEW_SESSION, NOT_AUTHORISED, None)
    await asyncio.sleep(0)

    assert heard.connected == []
    assert heard.shown == []
    assert owner.has_connected is False
    assert len(logged(caplog, mqtt_module.__name__)) == 1
    assert [key_of(told) for told in heard.failures] == ["mqtt_login_not_accepted"]
    await owner.stop()


async def test_a_client_only_published_through_shows_nothing() -> None:
    owner, heard = _owner()
    connecting = asyncio.create_task(
        owner.connect_to_publish("192.0.2.1", 1883, "", "")
    )
    client = await _wait_for_client_number(1)

    owner.on_connect(client, None, NEW_SESSION, ACCEPTED, None)
    assert await connecting is client
    owner.on_disconnect(client, None, NOT_FROM_THE_BROKER, LOST, None)
    owner.on_connect_fail(client, None)
    await asyncio.sleep(0)

    assert (heard.shown, heard.failures) == ([], [])
    await owner.stop()


async def test_a_refused_connection_is_not_a_place_to_clean_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mqtt_module, "PUBLISH_CONNECT_TIMEOUT", 0.05)
    owner, _ = _owner()
    cleaning_up = asyncio.create_task(
        owner.connect_to_publish("192.0.2.1", 1883, "", "")
    )
    client = await _wait_for_client_number(1)

    owner.on_connect(client, None, NEW_SESSION, NOT_AUTHORISED, None)

    assert await cleaning_up is None
    await _wait_until_stopped(client)


async def test_deleting_does_not_wait_for_a_stuck_client_to_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mqtt_module, "PUBLISH_CONNECT_TIMEOUT", 0.01)
    managed = Managed("mqtt_hass", ListenerCount())
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)
    await managed.manager.set_active(managed.id, False)
    await _wait_until_stopped(client)

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    cleanup_client.stop_may_finish.clear()  # stuck in a DNS lookup
    await asyncio.wait_for(removing, 1)

    assert "loop_stop" not in cleanup_client.calls
    cleanup_client.stop_may_finish.set()
    await _wait_until_stopped(cleanup_client)


def test_a_stop_in_the_background_outlives_the_loop() -> None:
    """Else the client goes on for ever, and looks up its broker again and
    again."""

    async def connect_and_stop() -> None:
        owner, _ = _owner()
        await owner.connect("192.0.2.1", 1883, "", "")
        owner.stop_in_background()

    asyncio.run(connect_and_stop())

    assert _the_only_client().stopped.wait(5)


async def test_a_stop_that_fails_counts_as_stopped(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(client: mqtt.Client) -> None:
        raise OSError("no thread to stop")

    owner, _ = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")
    with monkeypatch.context() as patched:
        patched.setattr(mqtt_module, "_disconnect_and_stop", broken)
        assert await owner.stop()
    assert len(logged(caplog, mqtt_module.__name__, logging.ERROR)) == 1
    _the_only_client().loop_stop()


async def test_stopping_closes_a_socket_paho_opened_after_the_disconnect() -> None:
    owner, _ = _owner()
    await owner.connect("192.0.2.1", 1883, "", "")
    client = _the_only_client()
    left_open = SocketLeftOpen()
    client.socket_opened_meanwhile = left_open

    await owner.stop()

    assert left_open.closed


@pytest.mark.parametrize("kind", ["mqtt_hass", "mqtt"])
async def test_a_reactivation_during_deletion_starts_no_client(kind: str) -> None:
    managed = Managed(kind, ListenerCount())
    first = await managed.activate()
    first.stop_may_finish.clear()  # paho's thread is slow to stop

    removing = asyncio.create_task(managed.remove())
    await _until(lambda: "disconnect" in first.calls)
    with pytest.raises(NotFound):  # the user activates it again meanwhile
        await managed.manager.set_active(managed.id, True)
    first.stop_may_finish.set()
    await removing

    assert len(made_clients) == 1
    assert _every_client_stopped()


async def test_a_reactivation_does_not_stop_the_deletions_own_connection() -> None:
    managed = Managed("mqtt_hass", ListenerCount())
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)
    await managed.manager.set_active(managed.id, False)
    await _wait_until_stopped(client)

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    with pytest.raises(NotFound):  # the user activates it again meanwhile
        await managed.manager.set_active(managed.id, True)
    _report_connection(managed.integration, cleanup_client)
    await removing

    assert len(made_clients) == 2
    assert "homeassistant/switch/ledfxplay/config" in cleanup_client.published
    await _until(_every_client_stopped)  # one stops in the background


async def test_an_integration_added_during_a_deletion_keeps_its_entry() -> None:
    """One with the same name, as a user who starts again would add."""
    managed = Managed("mqtt_hass", ListenerCount())
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)

    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)  # waits for its CONNACK
    replacement = managed.manager.add(
        "mqtt_hass", {"name": "mqtt_hass", "topic": "homeassistant"}
    )
    _report_connection(managed.integration, cleanup_client)
    await removing

    assert managed.manager.get(managed.id) is None
    assert managed.manager.get(replacement.id) is replacement
    stored = [entry.id for entry in managed.core.config.integrations]
    assert stored == [replacement.id]


async def _replaced_during_its_deletion(
    managed: Managed, topic: str = "homeassistant"
) -> tuple[asyncio.Task[None], RecordingClient, MQTT_HASS]:
    """Delete the integration, and switch a new one on while the old one's
    clean-up waits for the broker. Returns the deletion, the client of the
    clean-up and the new integration."""
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)
    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    replacement = managed.manager.add(
        "mqtt_hass", {"name": "mqtt_hass", "topic": topic}
    )
    assert isinstance(replacement, MQTT_HASS)
    await managed.manager.set_active(replacement.id, True)
    return removing, cleanup_client, replacement


async def test_a_new_integration_connects_after_the_old_ones_clean_up() -> None:
    """Else the clean-up takes away what the new one has announced (#2231)."""
    managed = Managed("mqtt_hass", ListenerCount())
    removing, cleanup_client, replacement = await _replaced_during_its_deletion(managed)
    await asyncio.sleep(0.05)
    assert len(made_clients) == 2
    assert replacement.status == Status.CONNECTING

    _report_connection(managed.integration, cleanup_client)
    await removing
    client = await _wait_for_client_number(3)

    assert "homeassistant/switch/ledfxplay/config" in cleanup_client.published
    assert client.on_connect == replacement._mqtt.on_connect
    assert not managed.manager.being_removed


async def test_a_new_integration_switched_off_while_it_waits_never_connects() -> None:
    managed = Managed("mqtt_hass", ListenerCount())
    removing, cleanup_client, replacement = await _replaced_during_its_deletion(managed)
    await asyncio.sleep(0.05)  # it waits
    await managed.manager.set_active(replacement.id, False)

    _report_connection(managed.integration, cleanup_client)
    await removing
    await asyncio.sleep(0.05)

    assert len(made_clients) == 2
    assert replacement.status == Status.DISCONNECTED


async def test_switched_off_and_on_while_it_waits_it_connects_once() -> None:
    managed = Managed("mqtt_hass", ListenerCount())
    removing, cleanup_client, replacement = await _replaced_during_its_deletion(managed)
    await asyncio.sleep(0.05)  # it waits
    await managed.manager.set_active(replacement.id, False)
    await managed.manager.set_active(replacement.id, True)

    _report_connection(managed.integration, cleanup_client)
    await removing
    await asyncio.sleep(0.05)

    assert len(made_clients) == 3


async def test_a_cancelled_clean_up_does_not_wait_for_a_stuck_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LedFx's exit waits for each task it cancels."""
    managed = Managed("mqtt_hass", ListenerCount())
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)
    confirming = asyncio.Event()

    async def never_confirmed(*_: object) -> None:
        confirming.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(managed.integration._mqtt, "publish_confirmed", never_confirmed)
    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    cleanup_client.stop_may_finish.clear()
    _report_connection(managed.integration, cleanup_client)
    await confirming.wait()

    removing.cancel()
    await asyncio.wait({removing}, timeout=1)
    ended_at_once = removing.cancelled()
    cleanup_client.stop_may_finish.set()

    assert ended_at_once
    await _wait_until_stopped(cleanup_client)


async def test_a_deletion_does_not_wait_for_a_stuck_client(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Else LedFx's exit waits too: for the request that deletes it."""
    managed = Managed("mqtt_hass", ListenerCount())
    client = await managed.activate()
    await _paho_reports_a_connection(managed.integration, client)

    async def nothing_confirmed(_: mqtt.Client, messages: list[Message]) -> object:
        return messages

    monkeypatch.setattr(
        managed.integration._mqtt, "publish_confirmed", nothing_confirmed
    )
    removing = asyncio.create_task(managed.remove())
    cleanup_client = await _wait_for_client_number(2)
    cleanup_client.stop_may_finish.clear()
    _report_connection(managed.integration, cleanup_client)

    await asyncio.wait({removing}, timeout=1)
    ended_at_once = removing.done()
    cleanup_client.stop_may_finish.set()

    assert ended_at_once
    [warning] = logged(caplog, hass_module.__name__)
    assert "light/ledfxscene" in warning.getMessage()
    await _wait_until_stopped(cleanup_client)


async def test_a_new_integration_that_waits_as_ledfx_stops_never_connects() -> None:
    managed = Managed("mqtt_hass", ListenerCount())
    removing, cleanup_client, replacement = await _replaced_during_its_deletion(managed)
    await asyncio.sleep(0.05)  # it waits
    replacement.retire()

    _report_connection(managed.integration, cleanup_client)
    await removing
    await asyncio.sleep(0.05)

    assert len(made_clients) == 2


async def test_a_new_integration_does_not_wait_for_ever(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(hass_module, "CLEAN_UP_WAIT", 0.05)
    managed = Managed("mqtt_hass", ListenerCount())
    removing, cleanup_client, replacement = await _replaced_during_its_deletion(managed)

    client = await _wait_for_client_number(3)  # the clean-up still waits

    assert client.on_connect == replacement._mqtt.on_connect
    assert len(logged(caplog, hass_module.__name__)) == 1
    _report_connection(managed.integration, cleanup_client)
    await removing


async def test_another_discovery_prefix_is_not_waited_for() -> None:
    managed = Managed("mqtt_hass", ListenerCount())
    removing, cleanup_client, _ = await _replaced_during_its_deletion(managed, "other")

    await _wait_for_client_number(3)  # the clean-up still waits

    _report_connection(managed.integration, cleanup_client)
    await removing


async def test_without_a_route_the_link_to_ledfx_is_this_computer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """As on a network for lights alone, which has no gateway. That is no fault,
    so nothing warns of it."""

    class NoRoute(socket.socket):
        @override
        def connect(self, address: object) -> None:
            raise OSError("Network is unreachable")

    monkeypatch.setattr(socket, "socket", NoRoute)
    monkeypatch.setattr(hass_module, "get_primary_ip", get_primary_ip)

    link = _hass(ListenerCount())._hass_device()["configuration_url"]

    assert str(link).startswith("http://127.0.0.1:")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
