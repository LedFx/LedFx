"""Which Sendspin servers LedFx can use, tried with a real one on loopback.

LedFx can only use a server with aiosendspin 11 or newer. Music Assistant 2.11,
the oldest that LedFx supports, has version 14. A server with less than 11 either
leaves out what LedFx's client needs to set up the connection (before aiosendspin
10), or names the client's group in a way that makes the client close it again
(aiosendspin 10). Neither error says so, so LedFx has to.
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

from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.events import AudioSourceErrorEvent
from ledfx.messages import Message, Told
from tests.test_utilities import mqtt_certificates as certificates
from tests.test_utilities.ports import port_of_its_own

if TYPE_CHECKING:
    from aiosendspin.models.core import StreamStartMessage
    from aiosendspin.noise.models import NoiseMsg1Payload
    from aiosendspin.server.client import SendspinClient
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

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from ledfx.sendspin.stream import SendspinAudioStream

        self.problems: list[Told | None] = []
        self.silent_as: list[str] = []
        self.heard: set[float] = set()
        self.ledfx = MagicMock(
            config_dir=None,
            now_playing=None,
            loop=asyncio.get_running_loop(),
            config=LedFxConfig.model_validate(
                {
                    "audio": {"audio_device_name": "SENDSPIN: living-room"},
                    "sendspin_servers": {"living-room": {}, "kitchen": {}},
                }
            ),
            quitting=False,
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
        # How many attempts to connect have ended, or the connections they made.
        self.ended = 0
        self._attempt = self.stream._connect_and_receive
        monkeypatch.setattr(self.stream, "_connect_and_receive", self._count_attempt)

    async def _count_attempt(self) -> None:
        try:
            await self._attempt()
        finally:
            self.ended += 1

    def is_connected(self) -> bool:
        return self.stream._connected_at is not None

    def hear(self, samples: NDArray[np.float32], *_more: object) -> None:
        self.heard.update(samples.tolist())

    def report_source_silence(self, reason: str) -> None:
        self.silent_as.append(reason)

    def report_source_unknown(self, reason: str) -> None: ...

    def point_at(self, host: Host) -> None:
        """Where the stream connects to from its next attempt on."""
        self.stream.config = {"server_url": f"ws://127.0.0.1:{host.port}/sendspin"}

    def listen_to(self, host: Host) -> None:
        self.point_at(host)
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
        # Nobody looks for it, and to announce itself would take it two seconds.
        await self.server.start_server(
            self.port, "127.0.0.1", advertise_addresses=[], discover_clients=False
        )
        return self.server

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.close()
            self.server = None

    async def accept_the_player(self) -> PlayerV1Role:
        """Let the client that connects play without pairing, as Music Assistant
        does, and wait until it has told its state."""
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
                # The server goes by 1000 until the client tells.
                and role.min_buffer_ms == 250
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
async def listener(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Listener]:
    """Closed before its host stops."""
    listener = Listener(monkeypatch)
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
    await happens(lambda: listener.ended >= 4)

    (problem,) = listener.problems
    assert isinstance(problem, Message)
    assert problem.key == "sendspin_server_too_old"
    (event,) = listener.error_events()
    assert event.message == str(problem)
    assert event.device_name == "SENDSPIN: living-room"
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == STREAM_LOGGER and record.levelno >= logging.WARNING
    ]
    assert str(problem) in warnings[-1]
    assert sum(str(problem) in warning for warning in warnings) == 1


@OLD_SERVERS
async def test_ledfx_tries_an_old_server_again_after_a_while(
    listener: Listener,
    host: Host,
    speak_as_an_old_one: Callable[[pytest.MonkeyPatch], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    speak_as_an_old_one(monkeypatch)
    await host.start()
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        await asyncio.sleep(seconds)

    as_the_stream_has_it = SimpleNamespace(**{**vars(asyncio), "sleep": sleep})
    monkeypatch.setattr("ledfx.sendspin.stream.asyncio", as_the_stream_has_it)

    listener.listen_to(host)
    await happens(lambda: bool(listener.problems))
    await happens(lambda: 60 in waits)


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


async def test_a_server_that_is_not_there_is_the_inputs_problem_until_it_is(
    listener: Listener, host: Host
) -> None:
    listener.listen_to(host)
    await happens(lambda: listener.ended >= 3)

    (problem,) = listener.problems  # told once
    assert isinstance(problem, Message)
    assert problem.key == "sound_server_not_reached"
    assert problem.values == {"address": f"ws://127.0.0.1:{host.port}/sendspin"}
    assert listener.error_events() == []  # API v1 says nothing new

    await host.start()
    await happens(lambda: listener.problems[-1] is None)
    assert len(listener.problems) == 2


async def test_failed_tries_count_anew_after_a_connection(
    listener: Listener, host: Host
) -> None:
    # The server is there all the time, and LedFx gets the address of nobody instead:
    # one that LedFx connects to while it starts or stops can leave it waiting.
    nobody = Host()
    await host.start()
    listener.listen_to(nobody)
    await happens(lambda: listener.ended >= 1)
    listener.point_at(host)
    await happens(listener.is_connected)

    listener.point_at(nobody)
    # As the watchdog does.
    loop, connecting = listener.stream._loop, listener.stream._reconnect_task
    assert loop is not None and connecting is not None
    loop.call_soon_threadsafe(connecting.cancel)
    await happens(lambda: listener.ended >= 3)

    assert not any(listener.problems)


async def test_a_server_that_never_answers_is_tried_again(
    listener: Listener, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx waited 5 minutes for one that took the connection and said nothing."""
    monkeypatch.setattr("ledfx.sendspin.connection._CONNECT_TIMEOUT_SECONDS", 0.2)
    taken: list[asyncio.StreamWriter] = []
    ended: list[asyncio.StreamWriter] = []

    async def say_nothing(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        taken.append(writer)
        await reader.read()  # until LedFx closes the connection
        ended.append(writer)
        writer.close()

    async def tasks_of_the_stream() -> set[str]:
        others = asyncio.all_tasks() - {asyncio.current_task()}
        return {str(getattr(task.get_coro(), "__name__", task)) for task in others}

    silent = await asyncio.start_server(say_nothing, "127.0.0.1", host.port)
    listener.listen_to(host)
    await happens(lambda: bool(listener.problems))
    await happens(lambda: len(ended) == 2)
    # LedFx waits 2 seconds now, until its third try.
    assert listener.stream._loop is not None
    left = asyncio.run_coroutine_threadsafe(
        tasks_of_the_stream(), listener.stream._loop
    )
    assert await asyncio.wrap_future(left) == {
        "_reconnect_loop",
        "_watchdog",
        "_feed_silence",
    }
    silent.close()

    assert len(taken) == 2
    (problem,) = listener.problems
    assert isinstance(problem, Message)
    assert problem.key == "sound_server_not_reached"


async def test_a_connection_without_sound_lasts_longer_than_a_try_to_connect(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Here Music Assistant's user has yet to let LedFx play."""
    monkeypatch.setattr("ledfx.sendspin.connection._CONNECT_TIMEOUT_SECONDS", 1.0)
    await host.start()
    listener.listen_to(host)
    await happens(listener.is_connected)
    connection = listener.stream._client

    await asyncio.sleep(1.5)
    await host.accept_the_player()

    assert listener.stream._client is connection
    assert listener.ended == 0


async def test_the_address_that_is_not_reached_is_told_without_its_login(
    listener: Listener, host: Host
) -> None:
    listener.stream.config = {
        "server_url": f"ws://me:s3cret@127.0.0.1:{host.port}/my-key/sendspin"
    }
    listener.stream.start()
    await happens(lambda: bool(listener.problems))
    assert "s3cret" not in str(listener.problems[0])
    assert "my-key" not in str(listener.problems[0])


async def test_one_failed_try_does_not_make_a_server_too_old(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    speak_as_before_version_10(monkeypatch)
    await host.start()

    listener.listen_to(host)
    await happens(lambda: listener.ended >= 1)

    assert listener.problems == []


async def test_two_failed_tries_count_only_in_a_row(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    speak_as_before_version_10(monkeypatch)
    await host.start()

    listener.listen_to(host)
    await happens(lambda: listener.ended >= 1)
    await host.stop()
    await happens(lambda: listener.ended >= 2)
    await host.start()
    await happens(lambda: listener.ended >= 3)

    assert listener.problems == []


async def test_a_server_that_answers_too_late_is_not_too_old(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aiosendspin.client import SendspinClient
    from aiosendspin.noise import HandshakeAbortedError

    async def time_out(_client: SendspinClient, _url: str) -> None:
        raise HandshakeAbortedError("no answer") from TimeoutError()

    monkeypatch.setattr(SendspinClient, "connect", time_out)

    listener.listen_to(host)
    await happens(lambda: listener.ended >= 2)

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
    assert "self-signed certificate" in str(problem.values["why"])

    await host.start()
    listener.stream.config = {"server_url": f"ws://127.0.0.1:{host.port}/sendspin"}
    await happens(lambda: listener.problems[-1] is None)


def test_a_reason_against_a_certificate_loses_its_full_stop() -> None:
    from ledfx.sendspin.stream import _certificate_refused

    error = ssl.SSLCertVerificationError()
    error.verify_message = (
        "IP address mismatch, certificate is not valid for '127.0.0.1'."
    )

    assert _certificate_refused(error).values == {
        "why": "IP address mismatch, certificate is not valid for '127.0.0.1'"
    }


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


async def group_with_a_speaker(
    listener: Listener, host: Host
) -> tuple[SendspinClient, SendspinClient]:
    """LedFx as the server knows it, and the speaker. Both ends know of the group:
    a server that still writes when LedFx closes can lose LedFx's goodbye."""
    server = await host.start()
    listener.listen_to(host)
    await host.accept_the_player()
    (ledfx,) = server.clients
    speaker = server.get_or_create_client("speaker")
    told: list[str | None] = []
    assert listener.stream._client is not None
    listener.stream._client.add_group_update_listener(
        lambda group: told.append(group.group_id)
    )
    await speaker.group.add_client(ledfx)
    await happens(lambda: speaker.group.group_id in told)
    return ledfx, speaker


async def test_ledfx_is_in_its_group_again_when_it_comes_back(
    listener: Listener, host: Host
) -> None:
    """After a restart, or when it opens the stream again (#3253)."""
    ledfx, speaker = await group_with_a_speaker(listener, host)

    await asyncio.to_thread(listener.stream.close)
    await happens(lambda: not ledfx.is_connected)
    listener.stream.start()
    await happens(lambda: ledfx.is_connected)

    assert ledfx.group is speaker.group


def quit_ledfx(ledfx: MagicMock) -> None:
    ledfx.quitting = True


def choose_another_input(ledfx: MagicMock) -> None:
    ledfx.config.audio = AudioConfig(audio_device_name="SENDSPIN: kitchen")


def remove_the_server(ledfx: MagicMock) -> None:
    del ledfx.config.sendspin_servers["living-room"]


@pytest.mark.parametrize(
    "end_it", [quit_ledfx, choose_another_input, remove_the_server]
)
async def test_the_group_does_not_wait_for_a_ledfx_that_somebody_took_away(
    listener: Listener, host: Host, end_it: Callable[[MagicMock], None]
) -> None:
    ledfx, speaker = await group_with_a_speaker(listener, host)

    end_it(listener.ledfx)
    await asyncio.to_thread(listener.stream.close)

    await happens(lambda: speaker.group.clients == [speaker])
    assert host.server is not None
    assert ledfx not in host.server.clients


async def test_the_server_finds_nothing_to_object_to(
    listener: Listener, host: Host, caplog: pytest.LogCaptureFixture
) -> None:
    """Music Assistant marks a client that breaks the protocol (#2248)."""
    caplog.set_level(logging.WARNING, logger="aiosendspin.server")
    await host.start()

    listener.listen_to(host)
    await host.accept_the_player()

    assert "non-compliant" not in caplog.text


async def test_the_server_sees_neither_volume_nor_mute(
    listener: Listener, host: Host
) -> None:
    """They would count for the volume and mute of LedFx's group (#3257)."""
    await host.start()
    listener.listen_to(host)
    player = await host.accept_the_player()

    assert player.state_supported_commands == []


async def test_a_volume_and_a_mute_that_the_server_sets_all_the_same_do_nothing(
    listener: Listener, host: Host, caplog: pytest.LogCaptureFixture
) -> None:
    from aiosendspin.models import PlayerCommand

    caplog.set_level(logging.DEBUG, logger="aiosendspin.client")
    await host.start()
    listener.listen_to(host)
    player = await host.accept_the_player()

    player.state_supported_commands = [PlayerCommand.VOLUME, PlayerCommand.MUTE]
    player.set_volume(0)
    player.set_mute(True)
    ignored = "Ignoring unsupported player command"
    await happens(lambda: caplog.text.count(ignored) == 2)

    assert listener.silent_as == ["sendspin_connected"]


async def test_the_server_sends_plain_sound(
    listener: Listener,
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Also one that could send FLAC, which LedFx would have to decode."""
    from aiosendspin.models import AudioCodec
    from aiosendspin.server.audio import AudioFormat

    # The server loads PyAV before it sends anything, but plain sound goes past it.
    monkeypatch.setitem(sys.modules, "av", ModuleType("av"))
    monkeypatch.setattr(
        "aiosendspin.server.roles.player.capabilities.flac_encoder_available",
        lambda: True,
    )
    server = await host.start()
    listener.listen_to(host)
    await host.accept_the_player()
    started: list[StreamStartMessage] = []
    assert listener.stream._client is not None
    listener.stream._client.add_stream_start_listener(started.append)

    playback = server.clients[0].group.start_stream()
    half_a_second = np.full(24000, 16384, dtype="<i2").tobytes()
    playback.prepare_audio(half_a_second, AudioFormat(48000, 16, 1))
    await playback.commit_audio()
    await happens(lambda: 0.5 in listener.heard)

    # Artwork starts on its own.
    (player,) = [each.payload.player for each in started if each.payload.player]
    assert (player.codec, player.sample_rate) == (AudioCodec.PCM, 48000)
    assert (player.bit_depth, player.channels) == (16, 1)
