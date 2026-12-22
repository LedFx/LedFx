import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Annotated

import paho.mqtt.client as mqtt
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx.api.jsonutil import dumps
from ledfx.configuration.fields import (
    ADVANCED,
    X_REQUIRED,
    X_V2,
    CoercedInt,
    InForms,
    Secret,
)
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.errors import Conflict, SafeMode

# from ledfx.events import Event
from ledfx.integrations import HOST_NOT_SHOWN, Integration, check_host_name
from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    call_on_loop,
    start_on_loop,
)
from ledfx.trouble import TroubleCode
from ledfx.utilities.security_utils import host_for_people

_LOGGER = logging.getLogger(__name__)

# Seconds that connect_to_publish waits for the broker to accept it.
PUBLISH_CONNECT_TIMEOUT = 5

# paho's names for a broker's answer to a wrong user name or password.
WRONG_LOGIN = ("Bad user name or password", "Not authorized")


class StartedClient:
    """A paho client MqttClient started, and what belongs to it alone."""

    def __init__(
        self,
        client: mqtt.Client,
        host: str,
        generation: GenerationTicket,
        hands_over_to_integration: bool,
    ) -> None:
        self.client = client
        # For a sentence to people.
        self.shown_host = host_for_people(host) or HOST_NOT_SHOWN
        # The generation it was started in: current until the next start
        # or stop.
        self.generation = generation
        # False for a client only published through: the integration hears
        # neither of its connection nor of its messages.
        self.hands_over_to_integration = hands_over_to_integration
        # Set when the broker accepts it.
        self.accepted = asyncio.Event()
        # Whether the broker accepted or refused its present connection.
        self.has_answer = False

    def is_current(self) -> bool:
        """Whether nothing has been started or stopped since."""
        return self.generation.is_current()


class MqttClient:
    """The paho client of an MQTT integration, from connect to stop.

    paho calls on_connect, on_disconnect and on_message on its network
    thread; each hands the call to the loop. There, a call from a client
    that is no longer the current one is dropped, and the rest go to the
    integration's handlers: on_connected for each connection (paho
    reconnects on its own and reports each one), on_message for each
    message, show_connected with True before on_connected, and with
    False when the connection is lost, and failed with the reason, for
    people, whenever an attempt to connect fails. A client started by
    connect_to_publish hands none of them to the integration.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        on_connected: Callable[[mqtt.Client], None],
        on_message: Callable[[mqtt.Client, mqtt.MQTTMessage], None],
        show_connected: Callable[[bool], None],
        failed: Callable[[TroubleCode, str], None],
    ) -> None:
        self._loop = loop
        self._on_connected = on_connected
        self._on_message = on_message
        self._show_connected = show_connected
        self._failed = failed
        # Each client started, and each stop, begins a new generation.
        self._clients = Generation()
        self._current: StartedClient | None = None
        # Whether the broker has ever accepted one of these clients, so it
        # may hold what the integration published.
        self.has_connected = False

    async def connect(self, host: str, port: int, username: str, password: str) -> None:
        """Loop only: start a client connecting to the broker at host:port,
        stopping the one before it."""
        await self._start(
            host, port, username, password, hands_over_to_integration=True
        )

    async def connect_to_publish(
        self, host: str, port: int, username: str, password: str
    ) -> mqtt.Client | None:
        """Loop only: start a client only to publish through, stopping the
        one before it: the integration does not hear of its connection, so
        it subscribes to nothing. Returns it once the broker accepts it.

        Returns None when the broker has not accepted it within
        PUBLISH_CONNECT_TIMEOUT seconds, having let it go; it stops in the
        background, as paho's thread may be stuck in a lookup. Returns None
        too when something newer was started or stopped meanwhile, which
        is then left alone."""
        started = await self._start(
            host, port, username, password, hands_over_to_integration=False
        )
        if started is None:
            return None
        try:
            await asyncio.wait_for(started.accepted.wait(), PUBLISH_CONNECT_TIMEOUT)
        except TimeoutError:
            if started.is_current():
                self._stop_in_background()
            return None
        if not started.is_current():
            return None
        return started.client

    async def _start(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        hands_over_to_integration: bool,
    ) -> StartedClient | None:
        """Loop only. Returns None, starting nothing, when something newer
        was started or stopped while the previous client was stopping. Raises
        NotAHostName for a host that can't be a host's name."""
        no_newer_change = await self.stop()
        if not no_newer_change:
            return None
        # In paho's look-up, it would end paho's thread.
        check_host_name(host)
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_connect = self.on_connect
        client.on_connect_fail = self.on_connect_fail
        client.on_disconnect = self.on_disconnect
        client.on_message = self.on_message
        if username:
            client.username_pw_set(username, password=password)
        started = StartedClient(
            client, host, self._clients.next(), hands_over_to_integration
        )
        self._current = started
        client.connect_async(host, port, 60)
        client.loop_start()
        return started

    async def stop(self) -> bool:
        """Loop only: disconnect the client from its broker, stop its
        network thread, and wait for that.

        Returns whether this stop is still the latest change: False when a
        newer client was started (or stopped) while this one was stopping,
        so a status that says disconnected would be out of date."""
        stopping = self._let_go_of_the_client()
        this_stop = self._clients.current()
        if stopping is not None:
            await _stop_on_a_thread_of_its_own(stopping)
        return this_stop.is_current()

    def _stop_in_background(self) -> None:
        """Loop only: stop as stop() does, without waiting; a task keeps
        the stop until it ends."""
        stopping = self._let_go_of_the_client()
        if stopping is not None:
            start_on_loop(self._loop, _stop_on_a_thread_of_its_own(stopping))

    def _let_go_of_the_client(self) -> mqtt.Client | None:
        """Loop only: start a new generation with no client, and return the
        client there was, for the caller to stop."""
        self._clients.next()
        current = self._current
        self._current = None
        if current is None:
            return None
        return current.client

    def on_connect(
        self,
        client: mqtt.Client,
        userdata: object,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        """paho network thread: hand the broker's answer to the loop."""
        _LOGGER.info("MQTT broker answered: %s", reason_code)
        call_on_loop(self._loop, self._connected, client, reason_code)

    def on_connect_fail(self, client: mqtt.Client, userdata: object) -> None:
        """paho network thread: hand to the loop that the broker could not be
        reached. paho tries again."""
        call_on_loop(self._loop, self._not_reached, client)

    def on_disconnect(
        self,
        client: mqtt.Client,
        userdata: object,
        flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        """paho network thread: hand the end of a connection to the loop."""
        call_on_loop(self._loop, self._disconnected, client)

    def on_message(
        self, client: mqtt.Client, userdata: object, message: mqtt.MQTTMessage
    ) -> None:
        """paho network thread: hand the message to the loop."""
        call_on_loop(self._loop, self._received, client, message)

    def _connected(self, client: mqtt.Client, reason_code: ReasonCode) -> None:
        started = self._started_as_current(client)
        if started is None:
            return  # stopped or replaced since paho reported its connection
        started.has_answer = True
        if reason_code.is_failure:
            _LOGGER.warning("The MQTT broker refused the connection: %s", reason_code)
            if reason_code.getName() in WRONG_LOGIN:
                code = TroubleCode.WRONG_LOGIN
                refusal = "did not accept the user name or password"
            else:
                code = TroubleCode.REFUSED
                refusal = "refused the connection"
            self._tell_failed(
                started, code, f"The MQTT broker at {started.shown_host} {refusal}"
            )
            return
        self.has_connected = True
        started.accepted.set()
        if started.hands_over_to_integration:
            self._show_connected(True)
            self._on_connected(client)

    def _disconnected(self, client: mqtt.Client) -> None:
        started = self._started_as_current(client)
        if started is None:
            return  # stopped or replaced: it was meant to end
        had_answer, started.has_answer = started.has_answer, False
        if not had_answer:
            self._tell_failed(
                started,
                TroubleCode.NOT_THIS_SERVICE,
                f"{started.shown_host} did not answer as an MQTT broker does",
            )
        if started.hands_over_to_integration:
            self._show_connected(False)

    def _not_reached(self, client: mqtt.Client) -> None:
        started = self._started_as_current(client)
        if started is not None:
            self._tell_failed(
                started, TroubleCode.NO_ANSWER, f"No answer from {started.shown_host}"
            )

    def _tell_failed(
        self, started: StartedClient, code: TroubleCode, reason: str
    ) -> None:
        if started.hands_over_to_integration:
            self._failed(code, reason)

    def _received(self, client: mqtt.Client, message: mqtt.MQTTMessage) -> None:
        started = self._started_as_current(client)
        if started is None:
            return  # stopped or replaced since paho received the message
        if started.hands_over_to_integration:
            self._on_message(client, message)

    def _started_as_current(self, client: mqtt.Client) -> StartedClient | None:
        """The record of ``client`` while it is the current client and
        nothing has been started or stopped since it was; otherwise None."""
        current = self._current
        if current is None or current.client is not client:
            return None
        if not current.is_current():
            return None
        return current


async def _stop_on_a_thread_of_its_own(client: mqtt.Client) -> None:
    """Loop only: run _disconnect_and_stop on a daemon thread, and wait for
    it to finish.

    Not in the executor: LedFx's exit waits for the executor's work, and a
    client still inside a connection attempt (a DNS lookup, an unreachable
    broker) would hold the exit up for as long as that attempt takes. A
    daemon thread ends with the process. The thread hands its end back
    through call_on_loop."""
    loop = asyncio.get_running_loop()
    stopped: asyncio.Future[None] = loop.create_future()
    threading.Thread(
        target=_stop_then_report,
        args=(client, loop, stopped),
        name="mqtt-stop",
        daemon=True,
    ).start()
    await stopped


def _stop_then_report(
    client: mqtt.Client,
    loop: asyncio.AbstractEventLoop,
    stopped: asyncio.Future[None],
) -> None:
    """The mqtt-stop thread: disconnect and stop client, then mark stopped
    done on the loop, whether or not the stop raised."""
    try:
        _disconnect_and_stop(client)
    finally:
        call_on_loop(loop, _mark_done, stopped)


def _mark_done(stopped: asyncio.Future[None]) -> None:
    """Loop only. The waiter may have been cancelled since."""
    if not stopped.done():
        stopped.set_result(None)


def _disconnect_and_stop(client: mqtt.Client) -> None:
    """Blocks until paho's network thread ends.

    A connection paho was still opening when disconnect() ran can finish
    before the thread ends, and paho then sends CONNECT on a socket
    nothing will close: it is closed once the thread has ended."""
    client.disconnect()
    client.loop_stop()
    socket_opened_meanwhile = client.socket()
    if socket_opened_meanwhile is not None:
        socket_opened_meanwhile.close()


def payload_text(message: mqtt.MQTTMessage) -> str | None:
    """What a message says. None, and a line in the log, when it is no text:
    anybody can publish to LedFx's topics."""
    try:
        # "-sig" leaves out a byte order mark, with which some programs begin.
        return message.payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        _LOGGER.warning("Ignored a message to %s that is not text", message.topic)
        return None


# v2 needs a topic, so that two LedFx on one broker don't share the default one.
_TOPIC_IN_V2: dict[str, JsonValue] = {
    "description": "First part of the topics LedFx uses. With 'ledfx', it starts "
    "the scene whose name or id is sent to ledfx/SCENE, and publishes to "
    "ledfx/STAT, ledfx/SCENES and ledfx/DEVICES. Each LedFx on a broker needs one "
    "of its own.",
    "examples": ["ledfx"],
}


class MQTT(Integration):
    """MQTT Integration"""

    NAME = "MQTT"
    DESCRIPTION = "MQTT Integration"
    TITLE = "MQTT"
    SUMMARY = "Buttons, sensors and other programs start your scenes with a message."

    class Config(PluginConfig):
        name: Annotated[str, ADVANCED] = Field(
            "MQTT",
            description="Name of this integration instance and associated settings",
            json_schema_extra={X_REQUIRED: True},
        )
        topic: str = Field(
            "",
            description="First part of the topics LedFx uses. With 'ledfx', it starts "
            "the scene whose name or id is sent to ledfx/SCENE, and publishes "
            "to ledfx/STAT, ledfx/SCENES and ledfx/DEVICES. Left empty, they "
            "start with a slash: /SCENE",
            json_schema_extra={X_REQUIRED: True, X_V2: _TOPIC_IN_V2},
        )
        ip_address: Annotated[
            str,
            InForms(
                title="Address of the broker",
                help="127.0.0.1 is the computer LedFx runs on.",
            ),
        ] = Field(
            "127.0.0.1",
            description="MQTT ip address",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[CoercedInt, ADVANCED] = Field(
            1883,
            description="MQTT port",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        username: Annotated[
            str,
            InForms(
                title="User name", help="Leave it empty if the broker asks for none."
            ),
        ] = Field("", description="MQTT username")
        password: Annotated[str, Secret()] = Field("", description="MQTT password")

    config = TypedConfig(Config)

    def __init__(self, ledfx, config, active, data):
        super().__init__(ledfx, config, active, data)

        self._ledfx = ledfx
        self._config = config
        self._mqtt = MqttClient(
            ledfx.loop,
            self._handle_connect,
            self._handle_message,
            self._show_connected,
            self._failed,
        )
        self._data = []
        self._listeners = []

    def _handle_connect(self, client: mqtt.Client) -> None:
        """Loop only: the client connected to the broker."""
        client.subscribe(f"{self.config.topic}/#")
        # client.publish(self.config.topic, "connected")
        client.publish(f"{self.config.topic}/STAT", "online")
        client.publish(
            f"{self.config.topic}/SCENES",
            dumps(self._ledfx.config.scenes),
        )
        client.publish(
            f"{self.config.topic}/DEVICES",
            dumps(self._ledfx.config.virtuals),
        )

    def _handle_message(self, client: mqtt.Client, msg: mqtt.MQTTMessage) -> None:
        """Loop only."""
        _LOGGER.info("%s %s", msg.topic, msg.payload)

        if msg.topic == f"{self.config.topic}/SCENE":
            wanted = payload_text(msg)
            if wanted is None:
                return
            # SET SCENE not_matt plz do a callable function like set_scene(scene_id)
            try:
                scene_id = self._ledfx.scenes.id_of_typed(wanted)
            except Conflict as exc:
                _LOGGER.warning("No scene activated: %.500s", exc.detail)
                return
            if scene_id is None:
                _LOGGER.warning('Scene "%.200s" does not exist', wanted)
                return

            try:
                self._ledfx.scenes.activate(scene_id)
            except SafeMode as exc:
                _LOGGER.debug(
                    "Scene %s not activated: %s",
                    self._ledfx.scenes.log_name(scene_id),
                    exc,
                )
            # SET SCENE END

    @property
    @override
    def address(self) -> str | None:
        return host_for_people(self.config.ip_address)

    async def connect(self):
        _LOGGER.info("Connecting to MQTT at %s", self._shown_address())
        await self._mqtt.connect(
            self.config.ip_address,
            self.config.port,
            self.config.username,
            self.config.password,
        )

    async def disconnect(self, msg: str | None = None) -> None:
        no_newer_activation = await self._mqtt.stop()
        if no_newer_activation:
            await super().disconnect(msg)
