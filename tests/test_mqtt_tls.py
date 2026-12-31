"""The MQTT integrations over TLS: both settings, both kinds (#2658)."""

import asyncio
import os
import socket
import ssl
import struct
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import paho.mqtt.client as mqtt
import pytest

import ledfx.integrations.mqtt as mqtt_module
import ledfx.integrations.mqtt_hass as hass_module
from ledfx.integrations import Status
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.messages import Message, Told
from ledfx.trouble import TroubleCode
from tests.test_utilities import mqtt_certificates as certificates
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loopback_broker import LoopbackBroker
from tests.test_utilities.sentences import key_of

both_kinds = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])
SELF_SIGNED = "certificate_signed_by_itself"


@pytest.fixture(autouse=True)
def paho_connects_again_soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its own wait is a second, also when it is told to stop meanwhile."""

    def wait(client: mqtt.Client) -> None:
        time.sleep(0.1)

    monkeypatch.setattr(mqtt.Client, "_reconnect_wait", wait)


@pytest.fixture(autouse=True)
def no_lookup_of_this_machines_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")


def _integration(
    kind: str, port: int, *, tls: bool = True, ca_certificate: str = ""
) -> MQTT | MQTT_HASS:
    """One that is switched off."""
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.thread_executor = None  # the loop's own
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    ledfx.scenes.last_activated.return_value = None
    settings = {
        "ip_address": "127.0.0.1",
        "port": port,
        "tls": tls,
        "ca_certificate": ca_certificate,
    }
    if kind == "mqtt":
        return MQTT(ledfx, MQTT.Config(topic="ledfx", **settings), False, {})
    return MQTT_HASS(ledfx, MQTT_HASS.Config(**settings), False, {})


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


async def _tls_broker(
    tmp_path: Path, certificate: str = certificates.FOR_LOCALHOST
) -> LoopbackBroker:
    key = (
        certificates.SELF_SIGNED_KEY
        if certificate == certificates.SELF_SIGNED
        else certificates.SERVER_KEY
    )
    broker = LoopbackBroker(
        ssl_context=certificates.server_context(tmp_path, certificate, key)
    )
    await broker.start()
    return broker


def test_tls_is_off_for_those_that_exist() -> None:
    mqtt_config = MQTT.Config(topic="ledfx")
    hass_config = MQTT_HASS.Config()
    assert (mqtt_config.tls, mqtt_config.ca_certificate) == (False, "")
    assert (hass_config.tls, hass_config.ca_certificate) == (False, "")


@both_kinds
async def test_tls_off_connects_plainly_whatever_the_authority_file_says(
    kind: str, tmp_path: Path
) -> None:
    broker = LoopbackBroker()
    await broker.start()
    integration = _integration(
        kind,
        broker.port,
        tls=False,
        ca_certificate=str(tmp_path / "missing.pem"),
    )
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_a_broker_with_its_own_certificate_authority(
    kind: str, tmp_path: Path
) -> None:
    broker = await _tls_broker(tmp_path)
    integration = _integration(
        kind,
        broker.port,
        ca_certificate=str(certificates.authority_file(tmp_path)),
    )
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_a_certificate_signed_by_itself_is_not_accepted(
    kind: str, tmp_path: Path
) -> None:
    broker = await _tls_broker(tmp_path, certificates.SELF_SIGNED)
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    trouble = integration.trouble
    assert trouble is not None
    assert key_of(trouble.told) == SELF_SIGNED
    assert trouble.code == TroubleCode.SETTINGS
    assert integration.status == Status.CONNECTING
    await integration.deactivate_and_wait()
    broker.stop()


@pytest.mark.parametrize("own_authority", [False, True])
@pytest.mark.parametrize(
    ("verify_code", "key"),
    [
        (10, "certificate_expired"),
        (9, "certificate_not_yet_valid"),
        (18, "certificate_signed_by_itself"),
        (62, "certificate_for_another_address"),
        (64, "certificate_for_another_address"),
        (20, "certificate_not_trusted"),
        (1, "certificate_not_accepted"),
    ],
)
def test_each_fault_of_a_certificate_has_its_own_sentence(
    verify_code: int, key: str, own_authority: bool
) -> None:
    error = ssl.SSLCertVerificationError(1, "certificate verify failed")
    error.verify_code = verify_code
    if key == "certificate_not_trusted":
        key += "_by_authority" if own_authority else "_by_computer"
    assert mqtt_module.why_tls_failed(error, own_authority).key == key


@both_kinds
async def test_each_failure_keeps_its_own_reason_when_the_loop_lags(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second attempt begins, and fails, before the loop hears of the first."""
    may_connect, third_began = threading.Event(), threading.Event()
    attempts: list[mqtt.Client] = []

    def reconnect(client: mqtt.Client) -> None:
        may_connect.wait(5)
        attempts.append(client)
        if len(attempts) == 1:
            error = ssl.SSLCertVerificationError(1, "certificate verify failed")
            error.verify_code = 18
            raise error
        if len(attempts) == 3:
            third_began.set()
        raise ConnectionRefusedError

    monkeypatch.setattr(mqtt.Client, "reconnect", reconnect)
    integration = _integration(kind, 1)
    told: list[str | None] = []

    def tell(code: TroubleCode, reason: Told) -> None:
        told.append(key_of(reason))

    monkeypatch.setattr(integration._mqtt, "_failed", tell)
    await integration.activate()
    await _until(lambda: integration._mqtt._current is not None)
    may_connect.set()
    assert third_began.wait(5)  # the loop does nothing meanwhile
    await _until(lambda: len(told) >= 2)
    assert told[:2] == [
        SELF_SIGNED,
        "address_not_answering",
    ]
    await integration.deactivate_and_wait()


@both_kinds
async def test_a_broker_that_stops_is_not_blamed_on_its_certificate(
    kind: str, tmp_path: Path
) -> None:
    broker = await _tls_broker(tmp_path, certificates.SELF_SIGNED)
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    assert integration.trouble is not None
    assert key_of(integration.trouble.told) == SELF_SIGNED
    broker.stop()
    await _until(
        lambda: (
            integration.trouble is not None
            and key_of(integration.trouble.told) == "address_not_answering"
        )
    )
    await integration.deactivate_and_wait()


@both_kinds
@pytest.mark.parametrize("resets", [True, False])
async def test_a_broker_without_tls_ends_the_connection(
    kind: str, resets: bool
) -> None:
    async def end(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read(4096)
        if resets:  # closing without a linger time sends a reset
            writer.get_extra_info("socket").setsockopt(
                socket.SOL_SOCKET,
                socket.SO_LINGER,
                struct.pack("hh" if os.name == "nt" else "ii", 1, 0),
            )
        writer.close()

    server = await asyncio.start_server(end, "127.0.0.1", 0)
    integration = _integration(kind, server.sockets[0].getsockname()[1])
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    trouble = integration.trouble
    assert trouble is not None
    assert trouble.reason == "The MQTT broker at 127.0.0.1 did not accept TLS."
    assert trouble.code == TroubleCode.SETTINGS
    await integration.deactivate_and_wait()
    server.close()


@both_kinds
async def test_a_server_that_never_answers_holds_nothing_up(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def say_nothing(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read()  # until the client gives up
        writer.close()

    monkeypatch.setattr(mqtt_module, "HANDSHAKE_TIMEOUT", 0.3)
    server = await asyncio.start_server(say_nothing, "127.0.0.1", 0)
    integration = _integration(kind, server.sockets[0].getsockname()[1])
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    assert integration.trouble is not None
    assert integration.trouble.reason == "No answer from 127.0.0.1."
    await asyncio.wait_for(integration.deactivate_and_wait(), 2)
    server.close()


@both_kinds
async def test_a_certificate_from_an_authority_this_computer_does_not_trust(
    kind: str, tmp_path: Path
) -> None:
    broker = await _tls_broker(tmp_path)
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    trouble = integration.trouble
    assert trouble is not None
    assert trouble.reason == (
        "The MQTT broker at 127.0.0.1 presented a certificate that is not "
        "trusted by this computer."
    )
    assert trouble.code == TroubleCode.SETTINGS
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_a_broker_that_sends_its_authority_along(
    kind: str, tmp_path: Path
) -> None:
    """The authority signed itself, as every one does. The broker's certificate
    did not."""
    broker = await _tls_broker(
        tmp_path, certificates.FOR_LOCALHOST + certificates.AUTHORITY
    )
    integration = _integration(kind, broker.port)
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    assert integration.trouble is not None
    assert integration.trouble.reason == (
        "The MQTT broker at 127.0.0.1 presented a certificate that is not "
        "trusted by this computer."
    )
    await integration.deactivate_and_wait()
    broker.stop()


@both_kinds
async def test_a_certificate_for_another_address_is_not_accepted(
    kind: str, tmp_path: Path
) -> None:
    broker = await _tls_broker(tmp_path, certificates.FOR_ANOTHER_ADDRESS)
    integration = _integration(
        kind,
        broker.port,
        ca_certificate=str(certificates.authority_file(tmp_path)),
    )
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    trouble = integration.trouble
    assert trouble is not None
    assert trouble.reason == (
        "The MQTT broker at 127.0.0.1 presented a certificate for another address."
    )
    assert trouble.code == TroubleCode.SETTINGS
    await integration.deactivate_and_wait()
    broker.stop()


NO_CERTIFICATE_THERE = "certificate_authority_not_found"


@both_kinds
@pytest.mark.parametrize("contents", [None, "not a certificate"])
async def test_an_authority_file_that_cannot_be_used_gives_up(
    kind: str,
    tmp_path: Path,
    contents: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = await _tls_broker(tmp_path)
    authority = tmp_path / "authority.pem"
    if contents is not None:
        authority.write_text(contents, encoding="ascii")
    attempts: list[mqtt_module.TlsSettings] = []
    context = mqtt_module._tls_context

    def counting(settings: mqtt_module.TlsSettings) -> ssl.SSLContext:
        attempts.append(settings)
        return context(settings)

    monkeypatch.setattr(mqtt_module, "_tls_context", counting)
    integration = _integration(kind, broker.port, ca_certificate=str(authority))
    await integration.activate()
    await _until(lambda: integration.trouble is not None)
    trouble = integration.trouble
    assert trouble is not None
    assert key_of(trouble.told) == NO_CERTIFICATE_THERE
    assert trouble.code == TroubleCode.SETTINGS
    await asyncio.sleep(0.3)
    assert integration.status == Status.DISCONNECTED
    assert len(attempts) == 1
    assert broker.connections_seen == 0
    await integration.deactivate_and_wait()
    broker.stop()


def _refusal(ca_certificate: str) -> str | None:
    with pytest.raises(mqtt_module.TlsSettingsError) as refused:
        mqtt_module._tls_context(mqtt_module.TlsSettings(True, ca_certificate))
    return key_of(refused.value.told)


def test_only_a_file_is_read(tmp_path: Path) -> None:
    assert _refusal(str(tmp_path)) == NO_CERTIFICATE_THERE
    if sys.platform != "win32":
        pipe = tmp_path / "pipe.pem"
        os.mkfifo(pipe)  # reading it would wait for somebody to write
        assert _refusal(str(pipe)) == NO_CERTIFICATE_THERE


@pytest.mark.parametrize(
    "path",
    [
        r"\\nas\share\authority.pem",
        "//nas/share/authority.pem",
        r"\/nas/share/authority.pem",
        r"  /\nas\share\authority.pem",
        r"\\?\C:\authority.pem",
        r"\\.\pipe\authority",
        r"\??\UNC\nas\share\authority.pem",
    ],
)
def test_the_authority_is_a_file_on_ledfxs_computer(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked_at: list[str] = []
    monkeypatch.setattr(os.path, "isfile", looked_at.append)
    assert _refusal(path) == "certificate_authority_not_on_this_computer"
    assert looked_at == []


@both_kinds
async def test_a_home_made_authority(kind: str, tmp_path: Path) -> None:
    """Also on Python 3.13 and newer, which ask for more by default."""
    broker = await _tls_broker(tmp_path, certificates.SIGNED_BY_HOME_MADE)
    authority = tmp_path / "home.pem"
    authority.write_text(certificates.HOME_MADE_AUTHORITY, encoding="ascii")
    integration = _integration(kind, broker.port, ca_certificate=str(authority))
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)
    assert integration.trouble is None
    await integration.deactivate_and_wait()
    broker.stop()


def test_with_this_computers_authorities_python_decides_what_to_check() -> None:
    context = mqtt_module._tls_context(mqtt_module.TlsSettings(True))
    assert context.verify_flags == ssl.create_default_context().verify_flags
    assert (context.verify_mode, context.check_hostname) == (ssl.CERT_REQUIRED, True)


class _SlowFirstLoad:
    """The first load of the trusted authorities waits for go_on. It ends in
    error, if there is one."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception | None = None
    ) -> None:
        self.started = threading.Event()
        self.go_on = threading.Event()
        self.ended = threading.Event()
        self.thread: threading.Thread | None = None
        self._error = error
        self._load = mqtt_module._tls_context
        monkeypatch.setattr(mqtt_module, "_tls_context", self._slowly)

    def _slowly(self, settings: mqtt_module.TlsSettings) -> ssl.SSLContext:
        if self.started.is_set():
            return self._load(settings)
        self.thread = threading.current_thread()
        self.started.set()
        try:
            self.go_on.wait(5)
            if self._error is not None:
                raise self._error
            return self._load(settings)
        finally:
            self.ended.set()

    async def end(self) -> None:
        """Let it go on, and give the loop time to take what came of it."""
        assert self.thread is not threading.current_thread()
        assert not self.ended.is_set()
        self.go_on.set()
        await _until(self.ended.is_set)
        await asyncio.sleep(0.3)


@both_kinds
async def test_switched_off_while_the_authorities_load(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They load off the loop, and it opens no connection afterwards."""
    first_load = _SlowFirstLoad(monkeypatch)
    broker = await _tls_broker(tmp_path)
    authority = str(certificates.authority_file(tmp_path))
    integration = _integration(kind, broker.port, ca_certificate=authority)
    await integration.activate()
    await _until(first_load.started.is_set)
    await integration.deactivate_and_wait()
    await first_load.end()
    assert broker.connections_seen == 0
    assert (integration.status, integration.trouble) == (Status.DISCONNECTED, None)
    broker.stop()


@both_kinds
async def test_an_older_load_that_fails_does_not_count(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_load = _SlowFirstLoad(monkeypatch, mqtt_module.TlsSettingsError("too late"))
    broker = await _tls_broker(tmp_path)
    authority = str(certificates.authority_file(tmp_path))
    integration = _integration(kind, broker.port, ca_certificate=authority)
    await integration.activate()
    await _until(first_load.started.is_set)
    await integration.deactivate_and_wait()
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)
    await first_load.end()
    assert (integration.status, integration.trouble) == (Status.CONNECTED, None)
    await integration.deactivate_and_wait()
    broker.stop()


async def test_home_assistant_cleans_up_over_tls(tmp_path: Path) -> None:
    broker = await _tls_broker(tmp_path)
    integration = _integration(
        "mqtt_hass",
        broker.port,
        ca_certificate=str(certificates.authority_file(tmp_path)),
    )
    assert isinstance(integration, MQTT_HASS)
    await integration.activate()
    await _until(lambda: integration.status == Status.CONNECTED)
    await integration.deactivate_and_wait()
    broker.published_topics.clear()  # what it announced
    await integration.on_delete()
    assert broker.connections_seen == 2
    prefix = integration.config.topic
    cleared = {
        f"{prefix}/{name}/config"
        for name in (
            "light/ledfxscene",
            "light/ledfxtransition",
            "select/ledfxaudio",
            "select/ledfxsceneselect",
            "select/ledfxtransitiontype",
            "number/ledfxtransitiontime",
            "sensor/ledfxpixelsensor",
            "switch/ledfxlights",
            "switch/ledfxplay",
        )
    } | {f"{prefix}/switch/ledfxlights/state", f"{prefix}/switch/ledfxplay/state"}
    await _until(lambda: cleared <= set(broker.published_topics))
    broker.stop()


def test_a_failed_handshake_closes_its_connection() -> None:
    """LedFx keeps the error to say why, and that keeps paho's socket too."""
    context = ssl.create_default_context()
    context.sslsocket_class = mqtt_module._BrokerSocket
    ours, brokers = socket.socketpair()
    with brokers:
        brokers.sendall(b"no TLS here")
        connection = context.wrap_socket(
            ours, server_hostname="broker", do_handshake_on_connect=False
        )
        with pytest.raises(ssl.SSLError):
            connection.do_handshake()
    assert connection.fileno() == -1  # closed


def _reasons_logged(caplog: pytest.LogCaptureFixture) -> list[str | None]:
    """Which sentences the log has, by themselves or as those of an error."""
    values = [
        getattr(value, "told", value)
        for record in caplog.records
        if isinstance(record.args, tuple)
        for value in record.args
    ]
    return [key_of(value) for value in values if isinstance(value, Message)]


async def test_home_assistant_says_why_it_could_not_clean_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(mqtt_module, "PUBLISH_CONNECT_TIMEOUT", 0.5)
    broker = await _tls_broker(tmp_path, certificates.SELF_SIGNED)
    integration = _integration("mqtt_hass", broker.port)
    assert isinstance(integration, MQTT_HASS)
    integration._mqtt.has_connected = True
    await integration.on_delete()
    assert SELF_SIGNED in _reasons_logged(caplog)
    broker.stop()


async def test_a_slow_load_does_not_hold_up_the_clean_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mqtt_module, "PUBLISH_CONNECT_TIMEOUT", 0.2)
    first_load = _SlowFirstLoad(monkeypatch)
    broker = await _tls_broker(tmp_path)
    authority = str(certificates.authority_file(tmp_path))
    integration = _integration("mqtt_hass", broker.port, ca_certificate=authority)
    assert isinstance(integration, MQTT_HASS)
    integration._mqtt.has_connected = True
    await asyncio.wait_for(integration.on_delete(), 2)
    await first_load.end()
    assert integration._mqtt._current is None
    assert broker.connections_seen == 0
    broker.stop()


async def test_home_assistant_does_not_wait_to_clean_up_without_its_authority(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    integration = _integration(
        "mqtt_hass", 1883, ca_certificate=str(tmp_path / "missing.pem")
    )
    assert isinstance(integration, MQTT_HASS)
    integration._mqtt.has_connected = True
    await integration.on_delete()
    assert NO_CERTIFICATE_THERE in _reasons_logged(caplog)
