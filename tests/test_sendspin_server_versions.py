"""Which Sendspin servers LedFx can use, tried with a real one on loopback.

LedFx needs a server with aiosendspin 11 or newer, as Music Assistant 2.10.14
is the first to have. An older one either leaves out what LedFx's client needs
to set up the connection (before aiosendspin 10), or names the client's group
in a way that makes the client close it again (aiosendspin 10). Neither error
says so, so LedFx has to.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.events import AudioSourceErrorEvent
from ledfx.messages import Message, Told
from tests.test_utilities import mqtt_certificates as certificates
from tests.test_utilities.ports import port_of_its_own

if TYPE_CHECKING:
    from aiosendspin.noise.models import NoiseMsg1Payload
    from aiosendspin.server.roles.player.v1 import PlayerV1Role
    from aiosendspin.server.server import SendspinServer

    from ledfx.sendspin.stream import SendspinAudioStream

pytest.importorskip("aiosendspin", exc_type=ImportError)

STREAM_LOGGER = "ledfx.sendspin.stream"


def speak_as_before_version_10(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server's first message lacks the kind of its key."""

    def without_the_category(message: NoiseMsg1Payload) -> str:
        return json.dumps({"psk_id": message.psk_id})

    monkeypatch.setattr(
        "aiosendspin.noise.models.NoiseMsg1Payload.to_json", without_the_category
    )


def speak_as_version_10(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server's groups have a UUID for an id."""

    def uuid_instead(_length: int) -> str:
        return str(uuid.uuid4())

    monkeypatch.setattr(
        "aiosendspin.server.group.secrets", SimpleNamespace(token_urlsafe=uuid_instead)
    )


OLD_SERVERS = pytest.mark.parametrize(
    "speak_as_an_old_one", [speak_as_before_version_10, speak_as_version_10]
)


class Listener:
    """A stream on the server, and what it told LedFx."""

    def __init__(self) -> None:
        from ledfx.sendspin.stream import SendspinAudioStream

        self.problems: list[Told | None] = []
        self.silent_as: list[str] = []
        self.heard: set[float] = set()
        self.ledfx = MagicMock(
            config_dir=None, now_playing=None, loop=asyncio.get_running_loop()
        )
        self.stream: SendspinAudioStream = SendspinAudioStream(
            config={},
            callback=self.hear,
            instance_id="test-instance",
            ledfx=self.ledfx,
            name="living-room",
            on_problem=self.problems.append,
            silence_observer=self,
        )

    def hear(self, samples: NDArray[np.float32], *_more: object) -> None:
        self.heard.update(samples.tolist())

    def report_source_silence(self, reason: str) -> None:
        self.silent_as.append(reason)

    def report_source_unknown(self, reason: str) -> None: ...

    def listen_to(self, host: Host) -> None:
        self.stream.config = {"server_url": f"ws://127.0.0.1:{host.port}/sendspin"}
        self.stream.start()

    def error_events(self) -> list[AudioSourceErrorEvent]:
        events = [call.args[0] for call in self.ledfx.events.fire_event.call_args_list]
        return [event for event in events if isinstance(event, AudioSourceErrorEvent)]


async def happens(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(15):
        while not condition():
            await asyncio.sleep(0.01)


class Host:
    """A machine with a Sendspin server."""

    def __init__(self) -> None:
        self.port = port_of_its_own()
        self.server: SendspinServer | None = None

    async def start(self) -> SendspinServer:
        from aiosendspin.noise import Identity, InMemoryServerPairingStore
        from aiosendspin.server.server import SendspinServer

        self.server = SendspinServer(
            asyncio.get_running_loop(),
            Identity.generate(),
            "test server",
            pairing_store=InMemoryServerPairingStore(),
        )
        await self.server.start_server(self.port, "127.0.0.1", discover_clients=False)
        return self.server

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.close()
            self.server = None

    async def accept_the_player(self) -> PlayerV1Role:
        """Let the client that connects play without pairing, as Music Assistant
        does, and wait until it has told its volume."""
        from aiosendspin.server.roles.player.v1 import PlayerV1Role

        server = self.server
        assert server is not None
        await happens(lambda: bool(server.clients))
        (client,) = server.clients
        await server.approve_unpaired(client.client_id)

        def players() -> list[PlayerV1Role]:
            return [
                role
                for role in client.active_roles
                if isinstance(role, PlayerV1Role)
                and role.get_player_volume() is not None
            ]

        await happens(lambda: bool(players()))
        return players()[0]

    async def restart(self) -> SendspinServer:
        await self.stop()
        return await self.start()


@pytest.fixture
async def host() -> AsyncIterator[Host]:
    host = Host()
    yield host
    await host.stop()


@pytest.fixture
async def listener(host: Host) -> AsyncIterator[Listener]:
    """Closed before its host stops."""
    listener = Listener()
    yield listener
    await asyncio.to_thread(listener.stream.close)


@OLD_SERVERS
async def test_an_old_server_is_the_inputs_problem(
    listener: Listener,
    host: Host,
    speak_as_an_old_one: Callable[[pytest.MonkeyPatch], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Told once, however often LedFx tries again."""
    speak_as_an_old_one(monkeypatch)
    await host.start()
    monkeypatch.setattr("ledfx.sendspin.stream._TOO_OLD_RETRY_SECONDS", 0.05)
    caplog.set_level(logging.DEBUG, logger=STREAM_LOGGER)

    listener.listen_to(host)
    await happens(lambda: caplog.text.count("Sendspin connection lost") >= 4)

    (problem,) = listener.problems
    assert isinstance(problem, Message)
    assert problem.key == "sendspin_server_too_old"
    assert "Music Assistant to version 2.10.14" in str(problem)
    (event,) = listener.error_events()
    assert event.message == str(problem)
    assert event.device_name == "SENDSPIN: living-room"
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == STREAM_LOGGER and record.levelno >= logging.WARNING
    ]
    assert warnings[-1] == f"Sendspin: {problem}"
    assert sum(str(problem) in warning for warning in warnings) == 1


@OLD_SERVERS
async def test_ledfx_tries_an_old_server_again_after_a_while(
    listener: Listener,
    host: Host,
    speak_as_an_old_one: Callable[[pytest.MonkeyPatch], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    speak_as_an_old_one(monkeypatch)
    await host.start()
    caplog.set_level(logging.DEBUG, logger=STREAM_LOGGER)

    listener.listen_to(host)
    await happens(lambda: bool(listener.problems))
    await happens(lambda: "retrying in 60s" in caplog.text)


@OLD_SERVERS
async def test_an_updated_server_is_no_problem_any_more(
    listener: Listener,
    host: Host,
    speak_as_an_old_one: Callable[[pytest.MonkeyPatch], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Long enough for the server to stop: aiohttp drops what comes in then, and a
    # client that connects at that moment holds the server up for a minute.
    monkeypatch.setattr("ledfx.sendspin.stream._TOO_OLD_RETRY_SECONDS", 1)
    with monkeypatch.context() as before_the_update:
        speak_as_an_old_one(before_the_update)
        await host.start()
        listener.listen_to(host)
        await happens(lambda: bool(listener.problems))
        await host.stop()
    await host.start()

    await happens(lambda: listener.problems[-1] is None)

    assert len(listener.problems) == 2


async def test_one_failed_try_does_not_make_a_server_too_old(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    speak_as_before_version_10(monkeypatch)
    await host.start()
    caplog.set_level(logging.DEBUG, logger=STREAM_LOGGER)

    listener.listen_to(host)
    await happens(lambda: "Sendspin connection lost (attempt=1)" in caplog.text)

    assert listener.problems == []


async def test_two_failed_tries_count_only_in_a_row(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    speak_as_before_version_10(monkeypatch)
    await host.start()
    caplog.set_level(logging.DEBUG, logger=STREAM_LOGGER)

    listener.listen_to(host)
    await happens(lambda: "Sendspin connection lost (attempt=1)" in caplog.text)
    await host.stop()
    await happens(lambda: "Sendspin connection lost (attempt=2)" in caplog.text)
    await host.start()
    await happens(lambda: "Sendspin connection lost (attempt=3)" in caplog.text)

    assert listener.problems == []


async def test_a_server_that_answers_too_late_is_not_too_old(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from aiosendspin.client import SendspinClient
    from aiosendspin.noise import HandshakeAbortedError

    async def time_out(_client: SendspinClient, _url: str) -> None:
        raise HandshakeAbortedError("no answer") from TimeoutError()

    monkeypatch.setattr(SendspinClient, "connect", time_out)
    caplog.set_level(logging.DEBUG, logger=STREAM_LOGGER)

    listener.listen_to(host)
    await happens(lambda: "Sendspin connection lost (attempt=2)" in caplog.text)

    assert listener.problems == []


async def test_a_refused_certificate_is_the_inputs_problem_until_ledfx_connects(
    listener: Listener, host: Host, tmp_path: Path
) -> None:
    context = certificates.server_context(
        tmp_path, certificates.SELF_SIGNED, certificates.SELF_SIGNED_KEY
    )
    behind_tls = await asyncio.start_server(
        lambda *_: None, "127.0.0.1", host.port, ssl=context
    )
    listener.stream.config = {"server_url": f"wss://127.0.0.1:{host.port}/sendspin"}
    async with behind_tls:
        listener.stream.start()
        await happens(lambda: bool(listener.problems))
    problem = listener.problems[0]
    assert isinstance(problem, Message)
    assert problem.key == "sendspin_certificate_refused"
    assert "self-signed certificate" in str(problem)

    await host.start()
    listener.stream.config = {"server_url": f"ws://127.0.0.1:{host.port}/sendspin"}
    await happens(lambda: listener.problems[-1] is None)


def test_a_certificate_for_another_address_is_told_with_one_full_stop() -> None:
    from ledfx.sendspin.stream import _certificate_refused

    error = ssl.SSLCertVerificationError()
    error.verify_message = (
        "IP address mismatch, certificate is not valid for '127.0.0.1'."
    )

    assert "not valid for '127.0.0.1'. The server needs" in str(
        _certificate_refused(error)
    )


async def test_a_server_that_restarts_is_not_too_old(
    listener: Listener, host: Host
) -> None:
    server = await host.start()
    listener.listen_to(host)
    await happens(lambda: bool(server.clients))
    for _ in range(3):
        server = await host.restart()
    await happens(lambda: bool(server.clients))

    assert listener.problems == []


async def test_the_server_finds_nothing_to_object_to(
    listener: Listener, host: Host, caplog: pytest.LogCaptureFixture
) -> None:
    """Music Assistant marks a client that breaks the protocol (#2248)."""
    caplog.set_level(logging.WARNING, logger="aiosendspin.server")
    await host.start()

    listener.listen_to(host)
    await host.accept_the_player()

    assert "non-compliant" not in caplog.text


async def test_the_servers_volume_and_mute_reach_the_stream(
    listener: Listener, host: Host
) -> None:
    """At volume 0 and while muted the music counts as silence."""
    await host.start()
    listener.listen_to(host)
    player = await host.accept_the_player()

    player.set_volume(30)
    player.set_mute(True)

    await happens(lambda: "sendspin_volume_changed" in listener.silent_as)
    await happens(lambda: "sendspin_muted" in listener.silent_as)


async def test_the_server_sees_the_volume_and_mute_that_it_set(
    listener: Listener, host: Host
) -> None:
    """It counts what LedFx reports, not what it asked for (#3248)."""
    await host.start()
    listener.listen_to(host)
    player = await host.accept_the_player()
    assert (player.volume, player.muted) == (100, False)

    player.set_volume(30)
    await happens(lambda: (player.volume, player.muted) == (30, False))
    player.set_mute(True)
    await happens(lambda: (player.volume, player.muted) == (30, True))
    player.set_mute(False)
    await happens(lambda: (player.volume, player.muted) == (30, False))


async def test_the_volume_and_mute_are_the_same_after_a_reconnect(
    listener: Listener, host: Host
) -> None:
    """Also for a server that has forgotten them."""
    await host.start()
    listener.listen_to(host)
    player = await host.accept_the_player()
    player.set_volume(30)
    player.set_mute(True)
    await happens(lambda: "sendspin_muted" in listener.silent_as)

    await host.restart()
    player = await host.accept_the_player()

    assert (player.volume, player.muted) == (30, True)


async def test_the_server_sends_plain_sound(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Also one that could send FLAC, which LedFx would have to decode."""
    from aiosendspin.server.audio import AudioFormat

    # The server loads PyAV before it sends anything, but plain sound goes past it.
    monkeypatch.setitem(sys.modules, "av", ModuleType("av"))
    monkeypatch.setattr(
        "aiosendspin.server.roles.player.capabilities.flac_encoder_available",
        lambda: True,
    )
    caplog.set_level(logging.INFO, logger=STREAM_LOGGER)
    server = await host.start()
    listener.listen_to(host)
    await host.accept_the_player()

    playback = server.clients[0].group.start_stream()
    half_a_second = np.full(24000, 16384, dtype="<i2").tobytes()
    playback.prepare_audio(half_a_second, AudioFormat(48000, 16, 1))
    await playback.commit_audio()
    await happens(lambda: 0.5 in listener.heard)

    assert "stream started: pcm 48000Hz 16bit 1ch" in caplog.text
