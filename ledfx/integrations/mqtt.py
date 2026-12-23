import asyncio
import contextlib
import logging
import os
import socket
import ssl
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, NamedTuple

import paho.mqtt.client as mqtt
from paho.mqtt.enums import MQTTErrorCode
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from pydantic import Field, JsonValue
from typing_extensions import override

from ledfx import messages
from ledfx.api.jsonutil import dumps
from ledfx.configuration.fields import (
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
    start_on_a_daemon_thread,
)
from ledfx.messages import Told
from ledfx.trouble import TroubleCode
from ledfx.utilities.security_utils import host_for_people

if TYPE_CHECKING:
    from paho.mqtt.client import SocketLike  # paho declares it for checkers only

_LOGGER = logging.getLogger(__name__)

# Seconds that connect_to_publish takes at most, until the broker accepts it.
PUBLISH_CONNECT_TIMEOUT = 5

# Seconds that publish_confirmed waits for the broker to confirm its messages.
CONFIRM_TIMEOUT = 5

# paho's names for a broker's answer to a wrong user name or password.
WRONG_LOGIN = ("Bad user name or password", "Not authorized")

# OpenSSL's codes (X509_V_ERR_*) for the certificate checks that fail most
# often. The library's own text for them is not shown: see Trouble.
_CERTIFICATE_EXPIRED = 10
_CERTIFICATE_NOT_YET_VALID = 9
_CERTIFICATE_SIGNED_BY_ITSELF = 18
_CERTIFICATE_NOT_TRUSTED = (2, 19, 20, 21, 24, 27)
_CERTIFICATE_FOR_ANOTHER_ADDRESS = (62, 64)


# Seconds that a TLS handshake waits for each answer: what paho gives a connection
# to open. It gives a handshake its keep-alive, a minute, for which a stop waits.
HANDSHAKE_TIMEOUT = 5.0


class _BrokerSocket(ssl.SSLSocket):
    @override
    def do_handshake(self, block: bool = False) -> None:
        self.settimeout(HANDSHAKE_TIMEOUT)
        try:
            super().do_handshake(block)  # paho makes it non-blocking afterwards
        except BaseException:
            # paho doesn't close it, and the error that LedFx keeps
            # (_keep_tls_failure) would hold it open.
            self.close()
            raise


# How a handshake fails. A broker without TLS may just reset the connection.
TlsFailure = ssl.SSLError | ConnectionResetError


@dataclass(frozen=True)
class TlsSettings:
    """How an MQTT integration connects when it uses TLS."""

    enabled: bool = False
    # A PEM file with the certificate authorities to trust instead of this
    # computer's. Empty: this computer's.
    ca_certificate: str = ""


class TlsSettingsError(Exception):
    """The TLS settings of an MQTT integration cannot be used. Its message
    is a sentence for people, written by LedFx."""


def _tls_context(settings: TlsSettings) -> ssl.SSLContext:
    """The context of a connection over TLS: the broker's certificate is
    checked, against the certificate authority in the settings or against the
    ones this computer trusts. Raises TlsSettingsError, with a sentence for
    people, when the file cannot be read as a certificate authority."""
    # create_default_context requires a certificate and checks its host name,
    # as a TLS client should.
    authority = settings.ca_certificate.strip()
    if not authority:
        return ssl.create_default_context()
    if _is_network_or_device_path(authority):
        raise TlsSettingsError(
            "The certificate authority has to be a file on the computer LedFx runs on"
        )
    path = os.path.expanduser(authority)
    try:
        # A pipe or a device could keep the reader waiting.
        context = (
            ssl.create_default_context(cafile=path) if os.path.isfile(path) else None
        )
    except (OSError, ValueError):  # SSLError, for what is no certificate, is an OSError
        context = None
    if context is None:
        raise TlsSettingsError(
            "LedFx found no PEM certificate at the path of the certificate "
            "authority in the settings"
        )
    # Python 3.13 and newer also refuse certificates that lack some extensions,
    # as home-made ones often do. The signature, the dates and the host name are
    # checked all the same.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def _is_network_or_device_path(path: str) -> bool:
    """Whether path names a file on another computer (//server/share/file), or
    is one of Windows' paths of devices. Looks at the text alone."""
    return path.replace("\\", "/").startswith(("//", "/??/"))


def tls_failure_reason(shown_host: str, error: TlsFailure, own_authority: bool) -> Told:
    """A sentence for people about a connection whose TLS handshake failed.
    own_authority: whether the certificate is checked against a certificate
    authority in the settings rather than against this computer's."""
    broker = f"The MQTT broker at {shown_host}"
    if not isinstance(error, ssl.SSLCertVerificationError):
        return f"{broker} did not accept TLS"
    code = getattr(error, "verify_code", None)
    if code == _CERTIFICATE_SIGNED_BY_ITSELF:
        return f"{broker} presented a certificate signed by itself"
    if code == _CERTIFICATE_EXPIRED:
        return f"{broker} presented a certificate that has expired"
    if code == _CERTIFICATE_NOT_YET_VALID:
        return f"{broker} presented a certificate that is not valid yet"
    if code in _CERTIFICATE_FOR_ANOTHER_ADDRESS:
        return f"{broker} presented a certificate for another address"
    if code in _CERTIFICATE_NOT_TRUSTED:
        trusted_by = (
            "the certificate authority in its settings"
            if own_authority
            else "this computer"
        )
        return f"{broker} presented a certificate that is not trusted by {trusted_by}"
    return f"LedFx did not accept the certificate presented by the MQTT broker at {shown_host}"


class Message(NamedTuple):
    topic: str
    payload: str
    # Whether the broker keeps it, for those who subscribe later.
    retain: bool = False


class StartedClient:
    """A paho client MqttClient started, and what belongs to it alone."""

    def __init__(
        self,
        client: mqtt.Client,
        host: str,
        generation: GenerationTicket,
        hands_over_to_integration: bool,
        own_authority: bool = False,
    ) -> None:
        self.client = client
        # For a sentence to people.
        self.shown_host = host_for_people(host) or HOST_NOT_SHOWN
        # Whether the broker's certificate is checked against a certificate
        # authority in the settings, rather than against this computer's.
        self.own_authority = own_authority
        # The error of the latest attempt to connect, if it failed in TLS: paho
        # says only that an attempt reached no broker (on_connect_fail).
        self.tls_failure: TlsFailure | None = None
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
        # Why the latest attempt that failed did, in a sentence for people.
        self.latest_failure: Told | None = None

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
        failed: Callable[[TroubleCode, Told], None],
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

    async def connect(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        tls: TlsSettings | None = None,
    ) -> None:
        """Loop only: start a client connecting to the broker at host:port,
        stopping the one before it. With tls.enabled, it connects over TLS."""
        await self._start(
            host, port, username, password, hands_over_to_integration=True, tls=tls
        )

    async def connect_to_publish(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        tls: TlsSettings | None = None,
    ) -> mqtt.Client | None:
        """Loop only: start a client only to publish through, stopping the
        one before it: the integration does not hear of its connection, so
        it subscribes to nothing. Returns it once the broker accepts it.

        Returns None when the broker has not accepted it within
        PUBLISH_CONNECT_TIMEOUT seconds of the call, having let it go; it stops in the
        background, as paho's thread may be stuck in a lookup. Returns None
        too when something newer was started or stopped meanwhile, which
        is then left alone."""
        started = None
        try:
            async with asyncio.timeout(PUBLISH_CONNECT_TIMEOUT):
                # Cut short, it has started no client: it waits only before that.
                started = await self._start(
                    host,
                    port,
                    username,
                    password,
                    hands_over_to_integration=False,
                    tls=tls,
                )
                if started is None:
                    return None
                await started.accepted.wait()
        except TimeoutError:
            if started is None:
                return None
            if started.latest_failure is not None:
                _LOGGER.warning("%s", started.latest_failure)
            if started.is_current():
                self.stop_in_background()
            return None
        except asyncio.CancelledError:
            if started is not None and started.is_current():
                self.stop_in_background()
            raise
        if not started.is_current():
            return None
        return started.client

    async def publish_confirmed(
        self, client: mqtt.Client, messages: Iterable[Message]
    ) -> list[Message]:
        """Loop only: publish messages, and wait until the broker has confirmed
        them all, for CONFIRM_TIMEOUT seconds at most. Returns those that it has
        not. paho sends them again when it loses its connection meanwhile and
        gets another."""
        confirmed: set[int] = set()

        def on_publish(
            client: mqtt.Client,
            userdata: object,
            message_id: int,
            reason_code: ReasonCode,
            properties: Properties,
        ) -> None:
            confirmed.add(message_id)  # on paho's thread

        client.on_publish = on_publish
        sent = {
            client.publish(
                message.topic, message.payload, 1, message.retain
            ).mid: message
            for message in messages
        }
        give_up_at = self._loop.time() + CONFIRM_TIMEOUT
        while not confirmed.issuperset(sent) and self._loop.time() < give_up_at:
            await asyncio.sleep(0.02)
        return [message for mid, message in sent.items() if mid not in confirmed]

    async def _start(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        hands_over_to_integration: bool,
        tls: TlsSettings | None = None,
    ) -> StartedClient | None:
        """Loop only. Returns None, starting nothing, when something newer
        was started or stopped while the previous client was stopping. Raises
        NotAHostName for a host that can't be a host's name, and
        TlsSettingsError when its TLS settings cannot be used."""
        no_newer_change = await self.stop()
        if not no_newer_change:
            return None
        # In paho's look-up, it would end paho's thread.
        check_host_name(host)
        context = None
        if tls is not None and tls.enabled:
            this_start = self._clients.current()
            try:
                # It reads files, and on Windows the system's certificates.
                context = await asyncio.to_thread(_tls_context, tls)
            except TlsSettingsError:
                if this_start.is_current():
                    raise
            if not this_start.is_current():
                return None
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_connect = self.on_connect
        client.on_connect_fail = self.on_connect_fail
        client.on_disconnect = self.on_disconnect
        client.on_message = self.on_message
        if username:
            client.username_pw_set(username, password=password)
        if context is not None:
            context.sslsocket_class = _BrokerSocket
            client.tls_set_context(context)
        started = StartedClient(
            client,
            host,
            self._clients.next(),
            hands_over_to_integration,
            own_authority=tls is not None and bool(tls.ca_certificate.strip()),
        )
        self._current = started
        client.user_data_set(started)  # for on_connect_fail
        if context is not None:
            _keep_tls_failure(client, started)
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
            await _start_stopping(self._loop, stopping)
        return this_stop.is_current()

    def stop_in_background(self) -> None:
        """Loop only: stop as stop() does, without waiting. It goes on also when
        the loop ends right after this."""
        stopping = self._let_go_of_the_client()
        if stopping is not None:
            _start_stopping(self._loop, stopping)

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
        reached, and the TLS error of this attempt: the next one clears it, and
        can begin before the loop gets here. paho tries again."""
        tls_failure = (
            userdata.tls_failure if isinstance(userdata, StartedClient) else None
        )
        call_on_loop(self._loop, self._not_reached, client, tls_failure)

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

    def _not_reached(self, client: mqtt.Client, tls_failure: TlsFailure | None) -> None:
        started = self._started_as_current(client)
        if started is None:
            return
        if tls_failure is not None:
            self._tell_failed(
                started,
                TroubleCode.SETTINGS,
                tls_failure_reason(
                    started.shown_host, tls_failure, started.own_authority
                ),
            )
            return
        self._tell_failed(
            started, TroubleCode.NO_ANSWER, f"No answer from {started.shown_host}"
        )

    def _tell_failed(
        self, started: StartedClient, code: TroubleCode, reason: Told
    ) -> None:
        started.latest_failure = reason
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


def _keep_tls_failure(client: mqtt.Client, started: StartedClient) -> None:
    """Have paho keep the error of a TLS handshake that failed while it
    reconnected, before it reports only that it reached no broker. A broker
    without TLS may just end the connection."""
    reconnect = client.reconnect

    def reconnect_keeping_tls_failure() -> MQTTErrorCode:
        started.tls_failure = None
        try:
            return reconnect()
        except (ssl.SSLError, ConnectionResetError) as error:
            started.tls_failure = error
            raise

    client.reconnect = reconnect_keeping_tls_failure  # type: ignore[method-assign]


def _start_stopping(
    loop: asyncio.AbstractEventLoop, client: mqtt.Client
) -> asyncio.Future[None]:
    """Loop only: start _disconnect_and_stop on a thread of its own. What it
    returns is done when that has ended.

    Not in the executor: LedFx's exit waits for the executor's work, and a
    client still inside a connection attempt (a DNS lookup, an unreachable
    broker) would hold the exit up for as long as that attempt takes."""

    def stop() -> None:
        try:
            _disconnect_and_stop(client)
        except Exception:  # it counts as stopped all the same
            _LOGGER.exception("The MQTT client did not stop cleanly")

    return start_on_a_daemon_thread(loop, stop, "mqtt-stop")


def _hang_up(client: mqtt.Client, userdata: object, sock: "SocketLike") -> None:
    """paho network thread: end a connection that was just opened."""
    if isinstance(sock, socket.socket):
        with contextlib.suppress(OSError):  # the broker has ended it already
            sock.shutdown(socket.SHUT_RDWR)


def _disconnect_and_stop(client: mqtt.Client) -> None:
    """Blocks until paho's network thread ends.

    A connection paho was still opening when disconnect() ran can finish
    before the thread ends. Paho would then use it, and send again what the
    broker has not confirmed, until it has: so paho finds it hung up. Nothing
    but this closes it, once the thread has ended."""
    client.on_socket_open = _hang_up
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


def wildcard_in_topic(config: Mapping[str, object], told: Told) -> dict[str, Told]:
    """For Integration.unusable_settings: + and # are for subscribing, and paho
    raises ValueError for a message to a topic with one. told says so."""
    topic = str(config.get("topic", ""))
    if "+" not in topic and "#" not in topic:
        return {}
    return {"topic": told}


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
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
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
        port: Annotated[
            CoercedInt,
            InForms(help="Usually 1883, or 8883 over TLS.", advanced=True),
        ] = Field(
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
        tls: Annotated[
            bool,
            InForms(
                title="Connect over TLS",
                help="The connection is encrypted, and the broker's certificate is checked. The port is then usually 8883.",
            ),
        ] = Field(False, description="Connect to the MQTT broker over TLS")
        ca_certificate: Annotated[
            str,
            InForms(
                title="Certificate authority",
                help="Used only over TLS: the path of a PEM file, on the computer LedFx runs on, with the authority that signed the broker's certificate. Leave it empty to trust the authorities that computer trusts.",
            ),
        ] = Field(
            "",
            description="Path to a PEM file with the certificate authority to trust",
        )

    config = TypedConfig(Config)

    @classmethod
    @override
    def unusable_settings(cls, config: Mapping[str, object]) -> dict[str, Told]:
        return wildcard_in_topic(
            config,
            messages.Message(
                "mqtt_topic_has_wildcard",
                "The topic can't have + or # in it: a broker takes no message for "
                "it then",
            ),
        )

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
        try:
            await self._mqtt.connect(
                self.config.ip_address,
                self.config.port,
                self.config.username,
                self.config.password,
                tls=TlsSettings(
                    enabled=self.config.tls,
                    ca_certificate=self.config.ca_certificate,
                ),
            )
        except TlsSettingsError as error:
            _LOGGER.warning("MQTT %s: %s", self.name, error)
            self._give_up(TroubleCode.SETTINGS, str(error))

    async def disconnect(self, msg: str | None = None) -> None:
        no_newer_activation = await self._mqtt.stop()
        if no_newer_activation:
            await super().disconnect(msg)
