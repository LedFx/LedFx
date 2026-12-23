"""Hue streaming on the device output lifecycle: the zone and the DTLS
stream, and the bounded HTTPS control plane. A fake bridge stands in for
requests.request, and fake senders for HueSender."""

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from ipaddress import IPv4Address
from json import dumps
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import requests
from ledfx_senders.frames import Frame

from ledfx.assets import AssetWork
from ledfx.audio_service import AudioService
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import HubEntry, HubLogin
from ledfx.core import LedFxCore
from ledfx.devices import DeviceManager
from ledfx.devices.hue import HueDevice, is_streamed_here
from ledfx.devices.output_supervisor import OpenAttempt, OutputNotReady
from ledfx.hue_bridge import ANOTHER_BRIDGE
from ledfx.log_queue import LogQueue
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core, device_context
from tests.test_utilities.device_output import (
    flush_and_wait,
    reason_offline,
    settle,
    use_fast_retries,
    wait_until,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)

ZONE = "12345678-1234-1234-1234-123456789abc"
OTHER_ZONE = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
# Longer than the supervisor's first retry delay (1 s).
REOPEN_TIMEOUT_S = 3.0


def config(**changes: object) -> HueDevice.Config:
    return HueDevice.Config.model_validate(
        {
            "name": "Hue",
            "ip_address": "127.0.0.1",
            "group_name": "Room",
            "username": "user",
            "clientkey": "11" * 16,
            "hue_application_id": "opaque-application",
            "entertainment_id": ZONE,
            "pixel_count": 2,
            "channel_ids": [7, 12],
            **changes,
        }
    )


def unpaired_config() -> HueDevice.Config:
    """A Hue just added: no credentials, no zone."""
    return HueDevice.Config.model_validate(
        {"name": "new", "ip_address": "127.0.0.1", "group_name": "Room"}
    )


@dataclass(frozen=True)
class BridgeRequest:
    """One HTTPS request the bridge received, as requests.request got it."""

    method: str
    url: str
    timeout: tuple[float, float]
    verify: bool


@dataclass(frozen=True)
class ZoneAction:
    """A zone start or stop the bridge received."""

    bridge: str
    application_key: str | None
    zone: str
    action: str


def reply(
    body: object, status: int = 200, headers: Mapping[str, str] | None = None
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = dumps(body).encode()
    response.headers.update(headers or {})
    return response


def zone_id(name: str) -> str:
    """The id of the bridge's zone named name: ZONE for "Room", OTHER_ZONE
    for any other."""
    return ZONE if name == "Room" else OTHER_ZONE


class FakeBridge:
    """A Hue bridge's HTTPS API, in place of requests.request. It pairs,
    passes the firmware check, and has one entertainment zone, ZONE, named
    "Room", with channels 7 and 12. It records each zone action, and the
    thread each request ran on."""

    def __init__(self) -> None:
        self.zone_actions: list[ZoneAction] = []
        self.request_threads: list[int] = []
        # (path, application key) of each GET.
        self.reads: list[tuple[str, str | None]] = []
        self.link_button_pressed = True
        self.revoked_usernames: set[str] = set()
        # The login that came with each request for a new one: none should.
        self.asked_to_pair_with: list[str | None] = []
        # Of the logins that it makes, in this order; then each is "paired".
        self.next_usernames: list[str] = []
        self.zone_names = ["Room"]
        self.firmware = "1948086000"
        # The application id /auth/v1 reports, by username.
        self.application_ids: dict[str, str] = {}
        # Malformed replies: a zone with no data, a zone action answered
        # with a list.
        self.zone_without_data = False
        self.zone_actions_answer_a_list = False
        # Paths whose GET times out.
        self.unanswered_paths: set[str] = set()
        self.channel_ids = [7, 12]
        # The y position the zone reports for each channel.
        self.channel_position: object = 0
        # A whole position for a channel, in place of the y one above.
        self.channel_positions: dict[int, dict[str, object]] = {}
        self.requests: list[BridgeRequest] = []
        # The address of each request, and the certificate that LedFx insisted on.
        self.insisted: list[tuple[str, str | None]] = []
        # How many zone stops fail (time out) before one succeeds.
        self.failing_stops = 0
        # The bridge has left the network: each request takes its whole
        # connect timeout to fail.
        self.gone = False
        # Another one, with this certificate, is at the address instead.
        self.certificate: str | None = None
        self.has_broken_tls = False
        # Zone actions are answered with errors, or refused (HTTP 403).
        self.reject_zone_actions = False
        self.refuse_zone_actions = False
        # The name of a zone another app streams to, if any: the bridge
        # then answers every start with errors.
        self.busy_zone: str | None = None
        self.start_entered = threading.Event()
        self._start_released = threading.Event()
        self._start_released.set()
        self.stop_entered = threading.Event()
        self._stop_released = threading.Event()
        self._stop_released.set()
        # A GET of held_path waits until release_read.
        self.held_path: str | None = None
        self.read_entered = threading.Event()
        self._read_released = threading.Event()
        self._read_released.set()

    def actions(self) -> list[str]:
        return [zone_action.action for zone_action in self.zone_actions]

    def hold_start(self) -> None:
        """Make the next zone start wait until release_start."""
        self._start_released.clear()

    def release_start(self) -> None:
        self._start_released.set()

    def hold_stop(self) -> None:
        """Make the next zone stop wait until release_stop."""
        self.stop_entered.clear()
        self._stop_released.clear()

    def release_stop(self) -> None:
        self._stop_released.set()

    def hold_read(self, path: str) -> None:
        """Make GETs of path wait until release_read."""
        self.held_path = path
        self._read_released.clear()

    def release_read(self) -> None:
        self._read_released.set()

    def request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, object] | None,
        headers: Mapping[str, str],
        timeout: tuple[float, float],
        verify: bool,
        allow_redirects: bool,
        certificate: str | None = None,
    ) -> requests.Response:
        self.request_threads.append(threading.get_ident())
        self.insisted.append((url.split("/")[2], certificate))
        self.requests.append(BridgeRequest(method, url, timeout, verify))
        if self.gone:
            time.sleep(timeout[0])
            raise requests.ConnectTimeout("the bridge has gone")
        if self.has_broken_tls:
            raise requests.exceptions.SSLError("wrong version number")
        if certificate not in (None, self.certificate or certificate):
            self.requests.pop()
            raise requests.exceptions.SSLError("Fingerprints did not match")
        host = url.split("/")[2]
        path = "/".join(url.split("/")[3:])
        key = headers.get("hue-application-key")
        if method == "PUT":
            assert json is not None
            return self._zone_action(host, key, path, str(json["action"]))
        if method == "POST":
            self.asked_to_pair_with.append(key)
            return self._pair()
        self.reads.append((path, key))
        if path == self.held_path:
            self.read_entered.set()
            assert self._read_released.wait(3), "the test did not release the read"
        if path in self.unanswered_paths:
            raise requests.ConnectTimeout("bounded read")
        return self._read(path, key)

    @contextmanager
    def connected_only_to(self, certificate: str) -> Generator[MagicMock, None, None]:
        """In place of the function of this name in ledfx.hue_bridge."""
        session = MagicMock(spec=requests.Session)
        session.request.side_effect = partial(self.request, certificate=certificate)
        yield session

    def _zone_action(
        self, host: str, key: str | None, path: str, action: str
    ) -> requests.Response:
        zone = path.rsplit("/", 1)[-1]
        self.zone_actions.append(ZoneAction(host, key, zone, action))
        if action == "start":
            self.start_entered.set()
            assert self._start_released.wait(3), "the test did not release the start"
        if action == "stop":
            self.stop_entered.set()
            assert self._stop_released.wait(3), "the test did not release the stop"
        if self.zone_actions_answer_a_list:
            return reply([])
        if self.refuse_zone_actions or key in self.revoked_usernames:
            return reply({}, status=403)
        if self.reject_zone_actions or (action == "start" and self.busy_zone):
            return reply({"errors": [{"description": "refused"}]})
        if action == "stop" and self.failing_stops > 0:
            self.failing_stops -= 1
            raise requests.ConnectTimeout("bounded stop")
        return reply({"errors": []})

    def _pair(self) -> requests.Response:
        if not self.link_button_pressed:
            return reply([{"error": {"description": "link button not pressed"}}])
        username = self.next_usernames.pop(0) if self.next_usernames else "paired"
        return reply([{"success": {"username": username, "clientkey": "22" * 16}}])

    def _read(self, path: str, key: str | None) -> requests.Response:
        if path == "api/config":
            return reply({"swversion": self.firmware})
        if path == "auth/v1":
            identity = self.application_ids.get(key or "", "opaque-discovered")
            return reply({}, headers={"hue-application-id": identity})
        if path == "clip/v2/resource/entertainment_configuration":
            zones = [
                {
                    "id": zone_id(name),
                    "id_v1": "/groups/1",
                    "metadata": {"name": name},
                    "status": "active" if name == self.busy_zone else "inactive",
                }
                for name in self.zone_names
            ]
            return reply({"data": zones})
        zone_paths = {
            f"clip/v2/resource/entertainment_configuration/{zone}"
            for zone in (ZONE, OTHER_ZONE)
        }
        if path in zone_paths and self.zone_without_data:
            return reply({"data": []})
        if path in zone_paths:
            channels = [
                {
                    "channel_id": channel,
                    "position": self.channel_positions.get(
                        channel, {"x": 0, "y": self.channel_position, "z": 0}
                    ),
                }
                for channel in self.channel_ids
            ]
            return reply({"data": [{"channels": channels}]})
        username = path.removeprefix("api/")
        if username in self.revoked_usernames:
            return reply([{"error": {"type": 1, "description": "unauthorized user"}}])
        return reply([])


class FakeSender:
    """Stands in for one HueSender. A blocked one's connect waits until it
    is released or closed."""

    def __init__(
        self,
        *,
        blocked: bool = False,
        failure: Exception | None = None,
        keepalive_failure: Exception | None = None,
    ) -> None:
        self.entered = threading.Event()
        # Raised by the keepalive only.
        self.keepalive_failure = keepalive_failure
        self.release = threading.Event()
        if not blocked:
            self.release.set()
        self.failure = failure
        self.closed = False
        # Closing waits until this is set.
        self.close_released = threading.Event()
        self.close_released.set()
        self.close_entered = threading.Event()
        self.frames: list[Frame] = []
        self.service_threads: list[int] = []

    def connect(self) -> None:
        self.entered.set()
        assert self.release.wait(2), "the test did not release the connect"
        if self.failure:
            raise self.failure
        if self.closed:
            raise ConnectionError("closed")

    def close(self) -> None:
        self.close_entered.set()
        assert self.close_released.wait(3), "the test did not release the close"
        self.closed = True
        self.release.set()

    def send(self, frame: Frame) -> None:
        if self.failure:
            raise self.failure
        self.frames.append(frame)

    def service(self) -> None:
        self.service_threads.append(threading.get_ident())
        if self.failure:
            raise self.failure
        if self.keepalive_failure:
            raise self.keepalive_failure


class FakeSenders:
    """Builds senders in place of HueSender: the queued ones in order, then
    plain ones. Records each sender built, and the zone and channels it
    was built for."""

    def __init__(self) -> None:
        self.queued: list[FakeSender] = []
        self.built: list[FakeSender] = []
        self.zones: list[str] = []
        self.channel_ids: list[tuple[int, ...]] = []
        self.psk_identities: list[bytes] = []

    def __call__(
        self,
        *,
        destination: str,
        psk_identity: bytes,
        client_key: bytes,
        entertainment_id: str,
        channel_ids: tuple[int, ...],
        port: int,
        connect_timeout: float,
        send_timeout: float,
        close_timeout: float,
    ) -> FakeSender:
        sender = self.queued.pop(0) if self.queued else FakeSender()
        self.built.append(sender)
        self.zones.append(entertainment_id)
        self.channel_ids.append(channel_ids)
        self.psk_identities.append(psk_identity)
        return sender


def streaming_to(device: HueDevice, senders: FakeSenders) -> FakeSender | None:
    """The sender frames go to, or None while no stream is open. Sends one
    frame to find out."""
    counts = [len(sender.frames) for sender in senders.built]
    flush_and_wait(device, np.zeros((2, 3)))
    for sender, count in zip(senders.built, counts, strict=True):
        if len(sender.frames) > count:
            return sender
    return None


async def wait_for_stream(
    device: HueDevice, senders: FakeSenders, sender: FakeSender
) -> None:
    """Wait until frames go to sender: a lost stream reopens after a
    backoff."""
    async with asyncio.timeout(REOPEN_TIMEOUT_S):
        while streaming_to(device, senders) is not sender:
            await asyncio.sleep(0.01)


@pytest.fixture
def bridge() -> Iterator[FakeBridge]:
    fake = FakeBridge()
    with (
        patch("ledfx.devices.hue.requests.request", side_effect=fake.request),
        patch("ledfx.devices.hue.connected_only_to", fake.connected_only_to),
    ):
        yield fake


@pytest.fixture
def senders() -> Iterator[FakeSenders]:
    fake = FakeSenders()
    with patch("ledfx.devices.hue.HueSender", side_effect=fake):
        yield fake


@pytest.fixture
async def device(bridge: FakeBridge, senders: FakeSenders) -> AsyncIterator[HueDevice]:
    """A paired Hue, on the test's running loop."""
    hue = HueDevice(device_context(), config())
    yield hue
    await hue.async_shutdown()


def test_constructing_a_hue_makes_no_request(bridge: FakeBridge) -> None:
    HueDevice(MagicMock(), config(hue_application_id=None))
    device = HueDevice(MagicMock(), unpaired_config())
    assert bridge.request_threads == []
    assert not device.is_active()


async def test_a_stream_starts_the_zone_then_connects(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    device.activate()
    await settle(device)
    assert bridge.actions() == ["start"]
    assert streaming_to(device, senders) is senders.built[0]
    assert senders.channel_ids == [(7, 12)]
    assert device.online


async def test_hue_sends_no_frame_until_its_stream_connects(
    device: HueDevice, senders: FakeSenders
) -> None:
    sender = FakeSender(blocked=True)
    senders.queued.append(sender)
    device.activate()
    try:
        assert await asyncio.to_thread(sender.entered.wait, 1)
        assert streaming_to(device, senders) is None
    finally:
        sender.release.set()
    await settle(device)
    assert streaming_to(device, senders) is sender


async def test_a_failed_connect_stops_the_zone_and_streams_nothing(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    senders.queued.append(FakeSender(failure=ConnectionError("rejected")))
    device.activate()
    await settle(device)
    assert streaming_to(device, senders) is None
    assert not device.online
    assert bridge.actions() == ["start", "stop"]


async def test_a_failed_zone_start_builds_no_sender(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    bridge.failing_stops = 0
    with patch(
        "ledfx.devices.hue.requests.request",
        side_effect=requests.ConnectTimeout("bounded start"),
    ):
        device.activate()
        await settle(device)
    assert senders.built == []
    assert not device.online


async def test_deactivating_during_the_zone_start_stops_it_without_connecting(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    bridge.hold_start()
    device.activate()
    assert await asyncio.to_thread(bridge.start_entered.wait, 2)
    device.deactivate()
    bridge.release_start()
    await settle(device)
    assert bridge.actions() == ["start", "stop"]
    assert senders.built == [], "no DTLS connect once output is unwanted"


async def test_deactivating_interrupts_a_running_connect(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    sender = FakeSender(blocked=True)
    senders.queued.append(sender)
    device.activate()
    assert await asyncio.to_thread(sender.entered.wait, 2)
    device.deactivate()
    # Closing the sender ends its connect well before the test's 2 s
    # release timeout would.
    async with asyncio.timeout(1):
        await settle(device)
    assert sender.closed
    assert bridge.actions() == ["start", "stop"]


async def test_a_late_interrupt_leaves_the_next_connect_alone(
    device: HueDevice, senders: FakeSenders
) -> None:
    """The interrupt of an open that went stale is queued on the loop: the
    next open can be connecting by the time it runs."""
    sender = FakeSender(blocked=True)
    senders.queued = [sender]
    device.activate()
    assert await asyncio.to_thread(sender.entered.wait, 2)
    device._interrupt_open()
    await asyncio.sleep(0.05)
    sender.release.set()
    await settle(device)
    assert not sender.closed
    assert streaming_to(device, senders) is sender


async def test_wanting_output_again_after_an_interrupted_connect_streams(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    interrupted, second = FakeSender(blocked=True), FakeSender()
    senders.queued.extend([interrupted, second])
    device.activate()
    assert await asyncio.to_thread(interrupted.entered.wait, 2)
    device.deactivate()
    device.activate()
    await wait_for_stream(device, senders, second)
    assert interrupted.closed
    assert bridge.actions() == ["start", "stop", "start"]
    assert device.online


async def test_shutdown_interrupts_a_running_connect(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    sender = FakeSender(blocked=True)
    senders.queued.append(sender)
    device.activate()
    assert await asyncio.to_thread(sender.entered.wait, 2)
    async with asyncio.timeout(1):
        await device.async_shutdown()
    assert sender.closed
    assert bridge.actions() == ["start", "stop"]


async def test_shutdown_during_a_long_zone_start_stops_the_zone(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    bridge.hold_start()
    device.activate()
    assert await asyncio.to_thread(bridge.start_entered.wait, 2)
    shutdown = asyncio.create_task(device.async_shutdown())
    await asyncio.sleep(0.2)
    assert not shutdown.done(), "the zone start must finish, to be stopped"
    bridge.release_start()
    async with asyncio.timeout(2):
        await shutdown
    assert bridge.actions() == ["start", "stop"]
    assert senders.built == []


async def test_a_config_change_stops_the_old_zone_with_its_old_credentials(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    device.activate()
    await settle(device)
    device.update_config({"ip_address": "127.0.0.2", "username": "new-user"})
    await settle(device)
    stop, start = bridge.zone_actions[1:3]
    assert stop == ZoneAction("127.0.0.1", "user", ZONE, "stop")
    assert (start.bridge, start.application_key, start.action) == (
        "127.0.0.2",
        "new-user",
        "start",
    )


async def test_a_config_change_mid_connect_streams_the_new_channels(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    first, second = FakeSender(blocked=True), FakeSender()
    senders.queued.extend([first, second])
    device.activate()
    assert await asyncio.to_thread(first.entered.wait, 2)
    device.update_config({"channel_ids": [12, 7]})
    await settle(device)
    assert first.closed
    assert bridge.actions() == ["start", "stop", "start"]
    assert senders.channel_ids == [(7, 12), (12, 7)]
    assert streaming_to(device, senders) is second


async def test_a_zone_whose_stop_failed_is_stopped_before_the_next_starts(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    first, second = FakeSender(), FakeSender()
    senders.queued.extend([first, second])
    device.activate()
    await settle(device)
    # The stop on deactivate fails, and so do the three tries before the
    # next start.
    bridge.failing_stops = 4
    device.deactivate()
    await settle(device)
    device.activate()
    await settle(device)
    assert bridge.actions().count("start") == 1
    assert not device.online
    # The supervisor retries after its backoff: the old zone stops first.
    await wait_for_stream(device, senders, second)
    assert bridge.actions()[-2:] == ["stop", "start"]


async def test_shutdown_stops_a_zone_whose_stop_failed_once(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    await device.async_shutdown()
    assert bridge.actions() == ["start", "stop", "stop"]


def other_tasks() -> set[asyncio.Task[object]]:
    """The tasks left running besides the test's own."""
    return asyncio.all_tasks() - {asyncio.current_task()}


async def cancel_the_rest() -> None:
    """Cancel every other task, as the core does once its wait for the
    devices is over. They end only when their blocking calls do."""
    for task in other_tasks():
        task.cancel()
    await asyncio.sleep(0.05)


async def test_a_zone_whose_stop_fails_after_the_drain_is_stopped_again(
    device: HueDevice, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(device, "OUTPUT_CLOSE_TIMEOUT_S", 0.05)
    bridge.hold_start()
    bridge.failing_stops = 1
    device.activate()
    assert await asyncio.to_thread(bridge.start_entered.wait, 2)
    # Its wait for the open is over, and no zone has started: nothing to
    # drain yet.
    await device.async_shutdown()
    assert bridge.actions() == ["start"]
    bridge.release_start()
    await asyncio.wait(other_tasks(), timeout=2)
    assert bridge.actions() == ["start", "stop", "stop"]


async def test_a_zone_stop_the_core_cancels_is_still_tried_again(
    device: HueDevice, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    device.activate()
    await settle(device)
    monkeypatch.setattr(device, "OUTPUT_CLOSE_TIMEOUT_S", 0.05)
    bridge.hold_stop()
    bridge.failing_stops = 1
    await device.async_shutdown()
    left = other_tasks()
    await cancel_the_rest()
    bridge.release_stop()
    await asyncio.wait(left, timeout=2)
    assert bridge.actions() == ["start", "stop", "stop"]


async def test_a_stream_close_the_core_cancels_still_stops_the_zone(
    device: HueDevice,
    bridge: FakeBridge,
    senders: FakeSenders,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device.activate()
    await settle(device)
    monkeypatch.setattr(device, "OUTPUT_CLOSE_TIMEOUT_S", 0.05)
    [sender] = senders.built
    sender.close_released.clear()
    await device.async_shutdown()
    left = other_tasks()
    await cancel_the_rest()
    sender.close_released.set()
    await asyncio.wait(left, timeout=2)
    assert bridge.actions() == ["start", "stop"]


async def test_a_retried_stop_the_core_cancels_uses_all_its_tries(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    bridge.failing_stops = 3
    device.deactivate()
    await settle(device)
    bridge.stop_entered.clear()
    bridge.hold_stop()
    stopping = asyncio.create_task(device.async_shutdown())
    assert await asyncio.to_thread(bridge.stop_entered.wait, 2)
    stopping.cancel()
    await asyncio.sleep(0.05)
    bridge.release_stop()
    with pytest.raises(asyncio.CancelledError):
        await stopping
    assert bridge.actions() == ["start", "stop", "stop", "stop", "stop"]


@pytest.mark.parametrize("already_failed", [False, True])
async def test_all_of_a_shutdown_has_one_time_limit_when_the_bridge_has_gone(
    device: HueDevice,
    bridge: FakeBridge,
    monkeypatch: pytest.MonkeyPatch,
    already_failed: bool,
) -> None:
    """Not one for each try to stop the zone: LedFx waits for them all."""
    monkeypatch.setattr("ledfx.devices.hue.SHUTDOWN_LIMIT_S", 0.5)
    device.activate()
    await settle(device)
    if already_failed:
        bridge.failing_stops = 1
        device.deactivate()
        await settle(device)
    bridge.gone = True
    started = time.monotonic()
    await device.async_shutdown()
    if left := other_tasks():
        await asyncio.wait(left)
    assert time.monotonic() - started < 2.5


async def test_a_stop_unanswered_until_the_time_limit_is_tried_once_more(
    device: HueDevice, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx deactivates a device before it shuts it down, so the first stop
    can still wait for its answer when the limit is over."""
    monkeypatch.setattr("ledfx.devices.hue.SHUTDOWN_LIMIT_S", 0.1)
    device.activate()
    await settle(device)
    bridge.hold_stop()
    bridge.failing_stops = 1
    device.deactivate()
    assert await asyncio.to_thread(bridge.stop_entered.wait, 2)
    shutdown = asyncio.create_task(device.async_shutdown())
    await asyncio.sleep(0.3)
    bridge.release_stop()
    await shutdown
    assert bridge.actions() == ["start", "stop", "stop"]


async def test_an_old_devices_retry_leaves_the_zone_a_new_device_started(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    """A Hue deleted and added again streams to the same zone."""
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    added_again = HueDevice(device_context(), config())
    added_again.activate()
    await settle(added_again)
    assert streaming_to(added_again, senders) is senders.built[1]
    await device.async_shutdown()
    assert bridge.actions() == ["start", "stop", "start"]
    await added_again.async_shutdown()
    assert bridge.actions() == ["start", "stop", "start", "stop"]


async def test_a_zone_starts_only_after_an_old_devices_stop_has_ended(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    """The bridge could otherwise act on the old stop last."""
    device.activate()
    await settle(device)
    bridge.hold_stop()
    device.deactivate()
    assert await asyncio.to_thread(bridge.stop_entered.wait, 2)
    added_again = HueDevice(device_context(), config())
    added_again.activate()
    await asyncio.sleep(0.1)
    before_the_stop_ended = bridge.actions()
    bridge.release_stop()
    await settle(added_again)
    assert before_the_stop_ended == ["start", "stop"]
    assert streaming_to(added_again, senders) is senders.built[1]
    await added_again.async_shutdown()


@pytest.mark.parametrize("busy_zone", ["Room", "Kitchen"])
async def test_a_zone_start_refused_while_another_app_streams_is_retried(
    bridge: FakeBridge,
    senders: FakeSenders,
    monkeypatch: pytest.MonkeyPatch,
    busy_zone: str,
) -> None:
    """Whichever of its zones the app uses: a bridge streams a limited
    number of zones at once."""
    use_fast_retries(monkeypatch)
    bridge.zone_names = ["Room", "Kitchen"]
    device = HueDevice(device_context(), config())
    bridge.busy_zone = busy_zone
    device.activate()
    await settle(device)
    assert reason_offline(device) == "Another app streams to the Hue bridge."
    assert senders.built == []
    assert "stop" not in bridge.actions(), "the zone is the other app's"
    bridge.busy_zone = None
    async with asyncio.timeout(REOPEN_TIMEOUT_S):
        while not device.online:
            await asyncio.sleep(0.01)
    assert streaming_to(device, senders) is senders.built[0]
    await device.async_shutdown()


@pytest.mark.parametrize("refusal", ["errors", "forbidden"])
async def test_a_refused_zone_start_waits_for_a_config_change(
    bridge: FakeBridge,
    senders: FakeSenders,
    refusal: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    device = HueDevice(device_context(), config())
    if refusal == "errors":
        bridge.reject_zone_actions = True
    else:
        bridge.refuse_zone_actions = True
    device.activate()
    await settle(device)
    # Past the supervisor's retry delays: not retried.
    await asyncio.sleep(0.4)
    assert bridge.actions().count("start") == 1
    assert senders.built == []
    assert (
        reason_offline(device)
        == {
            "errors": "The Hue bridge refused to start the entertainment area.",
            "forbidden": "The Hue bridge does not accept LedFx's login.",
        }[refusal]
    )
    bridge.reject_zone_actions = bridge.refuse_zone_actions = False
    device.update_config({"udp_port": 2101})
    await settle(device)
    assert bridge.actions()[-1] == "start"
    assert device.online
    await device.async_shutdown()


async def test_a_lost_stream_reopens_with_backoff(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    first, second = FakeSender(), FakeSender()
    senders.queued.extend([first, second])
    device.activate()
    await settle(device)
    await wait_until(lambda: bool(first.service_threads))
    first.failure = ConnectionError("idle transport loss")
    await wait_until(lambda: bridge.actions() == ["start", "stop"])
    await settle(device)
    # Lost and stopped, and not reopened at once.
    assert first.closed
    assert bridge.actions() == ["start", "stop"]
    assert len(senders.built) == 1
    assert not device.online
    await wait_for_stream(device, senders, second)
    assert bridge.actions() == ["start", "stop", "start"]


async def test_the_keepalive_runs_off_the_loop(
    device: HueDevice, senders: FakeSenders
) -> None:
    device.activate()
    await settle(device)
    [sender] = senders.built
    await wait_until(lambda: bool(sender.service_threads))
    assert threading.get_ident() not in sender.service_threads


async def test_a_failed_send_reopens_without_stopping_the_new_keepalive(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    first, second = FakeSender(), FakeSender()
    senders.queued.extend([first, second])
    device.activate()
    await settle(device)
    first.failure = ConnectionError("render failure")
    await asyncio.to_thread(device.flush, np.zeros((2, 3)))
    await wait_for_stream(device, senders, second)
    assert bridge.actions() == ["start", "stop", "start"]
    assert first.closed and not second.closed
    calls = len(second.service_threads)
    # The old stream must not stop it.
    await wait_until(lambda: len(second.service_threads) > calls)


async def test_deactivating_twice_stops_the_zone_once(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    device.deactivate()
    device.deactivate()
    await settle(device)
    assert bridge.actions() == ["start", "stop"]


async def test_adding_a_hue_pairs_then_discovers_its_zone_off_the_loop(
    bridge: FakeBridge,
) -> None:
    bridge.channel_ids = [12, 7]
    device = HueDevice(device_context(), unpaired_config())
    await device.async_initialize()
    stored = device.config.as_dict()
    assert stored["username"] == "paired"
    assert stored["channel_ids"] == (12, 7)
    assert stored["hue_application_id"] == "opaque-discovered"
    assert stored["pixel_count"] == 2
    assert threading.get_ident() not in bridge.request_threads
    assert not device.is_active()
    await device.async_shutdown()


async def test_an_idle_hue_shows_online_when_its_bridge_answers(
    bridge: FakeBridge,
) -> None:
    device = HueDevice(device_context(), config())
    await device.async_initialize()
    assert device.online and not device.is_active()
    await device.async_shutdown()


async def test_ledfx_knows_which_zones_it_streams_to(
    device: HueDevice, bridge: FakeBridge
) -> None:
    here = IPv4Address("127.0.0.1")
    assert not is_streamed_here(here, ZONE)
    device.activate()
    await settle(device)
    assert is_streamed_here(here, ZONE)
    assert not is_streamed_here(IPv4Address("127.0.0.2"), ZONE)
    device.deactivate()
    await settle(device)
    assert not is_streamed_here(here, ZONE)
    await device.async_shutdown()


async def test_revoked_credentials_pair_again(bridge: FakeBridge) -> None:
    bridge.revoked_usernames = {"user"}
    device = HueDevice(device_context(), config())
    await device.async_initialize()
    stored = device.config.as_dict()
    assert stored["username"] == "paired"
    assert stored["clientkey"] == "22" * 16
    # Discovered again, for the new username.
    assert stored["hue_application_id"] == "opaque-discovered"
    assert ("auth/v1", "paired") in bridge.reads
    await device.async_shutdown()
    assert bridge.asked_to_pair_with == [None]


async def test_an_unpaired_hue_says_so(bridge: FakeBridge) -> None:
    device = HueDevice(device_context(), unpaired_config())
    device.activate()
    await settle(device)
    assert reason_offline(device) == "LedFx is not paired with the Hue bridge."
    await device.async_shutdown()


async def test_a_hue_whose_pairing_was_not_stored_says_so(bridge: FakeBridge) -> None:
    """A username, but no client key yet: the zone is found, and the
    stream can't start."""
    device = HueDevice(device_context(), config(clientkey=None))
    device.activate()
    await settle(device)
    assert reason_offline(device) == "LedFx is not paired with the Hue bridge."
    await device.async_shutdown()


async def test_a_hue_that_needs_the_hue_app_says_what_to_do_there(
    bridge: FakeBridge,
) -> None:
    bridge.zone_names = []
    device = HueDevice(device_context(), config())
    device.activate()
    await settle(device)
    assert reason_offline(device) == (
        "The Hue bridge has no entertainment area with this name. Make it in the Hue app."
    )
    bridge.firmware = "1"
    device.update_config({"group_name": "Kitchen"})
    await settle(device)
    assert reason_offline(device) == (
        "The Hue bridge's firmware is too old. Update it in the Hue app."
    )
    await device.async_shutdown()


async def test_a_hue_never_quotes_what_the_bridge_answers(bridge: FakeBridge) -> None:
    bridge.firmware = "secret-token"
    device = HueDevice(device_context(), config())
    device.activate()
    await settle(device)
    assert "secret-token" not in reason_offline(device)
    await device.async_shutdown()


async def test_a_hue_whose_zone_is_missing_cannot_be_added(bridge: FakeBridge) -> None:
    bridge.zone_names = []
    device = HueDevice(device_context(), unpaired_config())
    with pytest.raises(ValueError, match="Entertainment zone"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_pairing_failure_destroys_unsaved_registry_entry(
    bridge: FakeBridge,
) -> None:
    bridge.link_button_pressed = False
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    devices = DeviceManager(core, context_of_core(core))
    core.devices = devices
    with pytest.raises(ValueError, match="Link Button"):
        await devices.add_new_device(
            "hue",
            {"name": "new", "ip_address": "127.0.0.1", "group_name": "Room"},
        )
    assert list(devices.values()) == []
    assert core.config.devices == []


async def test_an_unresolved_bridge_address_is_logged(
    device: HueDevice,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fail(*args: object) -> IPv4Address:
        raise OutputNotReady("bridge.local does not resolve")

    monkeypatch.setattr("ledfx.devices.context.look_up", fail)
    with caplog.at_level(logging.WARNING):
        await device.resolve_address()
    assert not device.online
    assert "bridge.local does not resolve" in caplog.text


async def test_no_bridge_request_looks_the_bridge_up_again(
    bridge: FakeBridge, senders: FakeSenders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The exit waits for the thread that a request runs in, and nothing can
    interrupt a lookup there."""

    async def found(host: str) -> IPv4Address:
        assert host == "bridge.local"
        return IPv4Address("127.0.0.2")

    monkeypatch.setattr("ledfx.devices.context.look_up", found)
    device = HueDevice(device_context(), unpaired_config())
    device.update_config({"ip_address": "bridge.local"})
    await device.async_initialize()
    device.activate()
    await settle(device)
    await device.async_shutdown()
    # Pairing, discovery and the zone's start and stop.
    assert {request.method for request in bridge.requests} == {"POST", "GET", "PUT"}
    assert bridge.actions() == ["start", "stop"]
    hosts = {request.url.split("/")[2] for request in bridge.requests}
    assert hosts == {"127.0.0.2"}


async def test_a_zone_is_stopped_where_its_bridge_is_now(
    bridge: FakeBridge, senders: FakeSenders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The router gave the bridge a new address: a stop that goes to the old one
    fails for good, and no zone starts before it."""
    addresses = {"bridge.local": IPv4Address("127.0.0.2")}

    async def found(host: str) -> IPv4Address:
        return addresses[host]

    monkeypatch.setattr("ledfx.devices.context.look_up", found)
    device = HueDevice(device_context(), config(ip_address="bridge.local"))
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)

    addresses["bridge.local"] = IPv4Address("127.0.0.3")
    device.activate()
    await settle(device)
    await device.async_shutdown()

    went_to = [(action.action, action.bridge) for action in bridge.zone_actions]
    assert went_to == [
        ("start", "127.0.0.2"),
        ("stop", "127.0.0.2"),
        ("stop", "127.0.0.3"),
        ("start", "127.0.0.3"),
        ("stop", "127.0.0.3"),
    ]


async def test_a_zone_that_did_not_stop_never_sends_its_login_to_another_bridge(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    bridge.failing_stops = 2
    device.update_config({"ip_address": "127.0.0.2", "username": "new-user"})
    await settle(device)
    await device.async_shutdown()

    stops_of_the_first = [
        (action.bridge, action.application_key)
        for action in bridge.zone_actions
        if action.action == "stop" and action.application_key == "user"
    ]
    # Tried again until it stopped, and always where it was started.
    assert len(stops_of_the_first) == 3
    assert set(stops_of_the_first) == {("127.0.0.1", "user")}


async def test_a_zone_is_stopped_where_its_bridge_has_moved_to(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    # Nobody is at the old address any more. It moves twice before it is asked.
    bridge.insisted.clear()
    device.bridge_moved("127.0.0.2", "first")
    device.bridge_moved("127.0.0.3", "second")
    await settle(device)

    assert [(action.action, action.bridge) for action in bridge.zone_actions] == [
        ("start", "127.0.0.1"),
        ("stop", "127.0.0.3"),
        ("start", "127.0.0.3"),
    ]
    # An announcement led there, so only the bridge may get a request.
    assert set(bridge.insisted) == {("127.0.0.3", "second")}


async def test_a_shutdown_stops_a_zone_of_an_unused_device_where_its_bridge_moved_to(
    device: HueDevice, bridge: FakeBridge
) -> None:
    """Nothing looks its address up any more."""
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    bridge.insisted.clear()
    device.bridge_moved("127.0.0.3", "its-own")
    await device.async_shutdown()

    last = bridge.zone_actions[-1]
    assert (last.action, last.bridge) == ("stop", "127.0.0.3")
    assert set(bridge.insisted) == {("127.0.0.3", "its-own")}


@pytest.mark.parametrize("has_moved_before", [False, True])
async def test_a_zone_that_did_not_stop_is_stopped_where_the_bridge_was_paired_with(
    device: HueDevice, bridge: FakeBridge, has_moved_before: bool
) -> None:
    """Whoever is at its old address by now gets neither login."""
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    assert len(device._failed_leases) == 1
    if has_moved_before:
        device.bridge_moved("127.0.0.2", "its-own")
    bridge.insisted.clear()
    bridge.zone_actions.clear()
    login = HubLogin(username="new-user", clientkey="22" * 16)
    device.bridge_paired("127.0.0.3", "its-own", login, is_another=False)
    device.activate()
    await settle(device)
    await device.async_shutdown()

    assert set(bridge.insisted) == {("127.0.0.3", "its-own")}
    actions = [(a.action, a.application_key) for a in bridge.zone_actions]
    assert actions == [
        ("stop", "new-user"),
        ("start", "new-user"),
        ("stop", "new-user"),
    ]


@pytest.mark.parametrize("is_in_use", [False, True])
@pytest.mark.parametrize("is_found_later", [False, True])
async def test_a_zone_waits_until_ledfx_knows_where_its_bridge_is(
    device: HueDevice,
    bridge: FakeBridge,
    monkeypatch: pytest.MonkeyPatch,
    is_in_use: bool,
    is_found_later: bool,
) -> None:
    """Its new address is a name that leads nowhere yet."""
    device.activate()
    await settle(device)
    if not is_in_use:
        bridge.failing_stops = 1
        device.deactivate()
        await settle(device)
        assert len(device._failed_leases) == 1
    is_found = False

    async def look_up(host: str) -> IPv4Address:
        assert host == "bridge.local"
        if not is_found:
            raise OutputNotReady("not found")
        return IPv4Address("127.0.0.3")

    monkeypatch.setattr("ledfx.devices.context.look_up", look_up)
    bridge.insisted.clear()
    bridge.zone_actions.clear()
    login = HubLogin(username="new-user", clientkey="22" * 16)
    device.bridge_paired("bridge.local", "its-own", login, is_another=False)
    await settle(device)
    device.deactivate()
    await settle(device)
    assert len(device._failed_leases) == 1
    is_found = is_found_later
    if is_found_later:
        device.activate()
        await settle(device)
    await device.async_shutdown()

    actions = [(a.action, a.application_key) for a in bridge.zone_actions]
    if is_found_later:
        assert set(bridge.insisted) == {("127.0.0.3", "its-own")}
        assert actions == [
            ("stop", "new-user"),
            ("start", "new-user"),
            ("stop", "new-user"),
        ]
    else:
        assert bridge.insisted == []


async def test_nothing_asks_a_bridge_while_ledfx_does_not_know_where_it_is(
    device: HueDevice, bridge: FakeBridge
) -> None:
    """Neither an open that is on its way, nor a close that ends late at the exit."""
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    device.bridge_moved("bridge.local", "its-own")
    bridge.insisted.clear()
    attempt = MagicMock(spec=OpenAttempt)
    attempt.is_current.return_value = True
    with pytest.raises(OutputNotReady):
        await device._stop_failed_zones(attempt)
    (lease,) = device._failed_leases
    device._draining = True
    await device._stop_zone_later(lease)
    assert bridge.insisted == []
    await device.async_shutdown()


async def test_no_more_tries_to_stop_a_zone_of_a_bridge_that_was_replaced(
    device: HueDevice, bridge: FakeBridge
) -> None:
    """The device gets another bridge while the first try runs."""
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    (lease,) = device._failed_leases
    bridge.zone_actions.clear()
    bridge.failing_stops = 3
    bridge.hold_stop()
    stopping = asyncio.create_task(
        asyncio.to_thread(device._stop_zone_sync, lease, None)
    )
    await asyncio.to_thread(bridge.stop_entered.wait, 3)
    login = HubLogin(username="new-user", clientkey="22" * 16)
    device._leases.add(lease)
    device.bridge_paired("127.0.0.1", "another", login, is_another=True)
    bridge.release_stop()
    await stopping
    assert bridge.actions() == ["stop"]
    await device.async_shutdown()


async def test_a_zone_is_stopped_with_the_login_it_has_when_there_is_no_other(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    device.update_config({"username": None})
    await settle(device)
    await device.async_shutdown()
    actions = [(a.action, a.application_key) for a in bridge.zone_actions]
    assert actions == [("start", "user"), ("stop", "user")]


async def test_a_zone_that_waits_for_its_stop_is_let_go_with_its_bridge(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    bridge.zone_actions.clear()
    login = HubLogin(username="new-user", clientkey="22" * 16)
    device.bridge_paired("127.0.0.1", "another", login, is_another=True)
    await device.async_shutdown()
    assert bridge.zone_actions == []


@pytest.mark.parametrize("is_another", [False, True])
async def test_a_stream_goes_on_after_a_new_pairing(
    device: HueDevice, bridge: FakeBridge, is_another: bool
) -> None:
    """The bridge may have forgotten the login that the zone was started with, so it is
    stopped with the new one. Another bridge has no such zone, and never gets that
    login."""
    device.activate()
    await settle(device)
    bridge.revoked_usernames = {"user"}
    bridge.insisted.clear()
    login = HubLogin(username="new-user", clientkey="22" * 16)
    device.bridge_paired("127.0.0.1", "its-own", login, is_another=is_another)
    await settle(device)

    actions = [(a.action, a.application_key) for a in bridge.zone_actions]
    assert actions == [
        ("start", "user"),
        *([("stop", "new-user")] if not is_another else ()),
        ("start", "new-user"),
    ]
    assert bridge.insisted[-1] == ("127.0.0.1", "its-own")


def hub_at(address: str, certificate: str | None) -> HubEntry:
    return HubEntry(
        id="hub_1",
        type="hue",
        name="Bridge",
        address=address,
        port=443,
        certificate=certificate,
    )


async def test_a_device_keeps_to_the_bridge_that_its_hub_knows(
    device: HueDevice,
) -> None:
    device.keep_to(hub_at("127.0.0.1", None))
    device.keep_to(hub_at("127.0.0.9", "a" * 64))  # not where the device is
    assert device._certificate() is None
    device.keep_to(hub_at("127.0.0.1", "a" * 64))
    assert device._certificate() == "a" * 64
    # Somebody has given it another login: whose, LedFx learns first.
    device.keep_to(hub_at("127.0.0.1", None))
    assert device._certificate() is None


async def test_the_zones_of_a_bridge_are_let_go_with_it(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.keep_to(hub_at("127.0.0.1", "a" * 64))
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    assert len(device._failed_leases) == 1
    bridge.zone_actions.clear()
    device.keep_to(hub_at("127.0.0.1", None))
    await device.async_shutdown()
    assert bridge.zone_actions == []


async def test_a_zone_goes_on_when_its_bridge_becomes_known(
    device: HueDevice, bridge: FakeBridge
) -> None:
    device.activate()
    await settle(device)
    device.keep_to(hub_at("127.0.0.1", "a" * 64))
    await device.async_shutdown()
    assert bridge.actions() == ["start", "stop"]


async def test_a_device_that_was_in_use_says_that_another_bridge_is_there(
    device: HueDevice, bridge: FakeBridge
) -> None:
    """Its zone can't be stopped, which comes first."""
    device.keep_to(hub_at("127.0.0.1", "a" * 64))
    device.activate()
    await settle(device)
    bridge.certificate = "b" * 64
    device.deactivate()
    await settle(device)
    device.activate()
    await settle(device)
    assert device.trouble is not None
    assert device.trouble.told == ANOTHER_BRIDGE
    # The bridge is back, and does not stop it: that is another trouble.
    bridge.certificate = None
    bridge.failing_stops = 3
    device.deactivate()
    device.activate()
    await settle(device)
    assert device.trouble.told != ANOTHER_BRIDGE
    await device.async_shutdown()


async def test_a_broken_connection_is_not_another_bridge(
    device: HueDevice, bridge: FakeBridge
) -> None:
    """While LedFx doesn't know which one it is."""
    bridge.has_broken_tls = True
    device.activate()
    await settle(device)
    await device.async_shutdown()
    assert device.trouble is not None
    assert device.trouble.told != ANOTHER_BRIDGE


@pytest.mark.parametrize("was_discovered", [False, True])
async def test_a_device_says_that_another_bridge_is_there(
    device: HueDevice, bridge: FakeBridge, was_discovered: bool
) -> None:
    if was_discovered:
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
    device.keep_to(hub_at("127.0.0.1", "a" * 64))
    bridge.certificate = "b" * 64
    bridge.requests.clear()
    device.activate()
    await settle(device)
    assert device.trouble is not None
    assert device.trouble.told == ANOTHER_BRIDGE
    assert bridge.requests == []
    await device.async_shutdown()


async def test_a_device_says_at_the_start_that_another_bridge_is_there(
    bridge: FakeBridge,
) -> None:
    device = HueDevice(device_context(), config())
    device.keep_to(hub_at("127.0.0.1", "a" * 64))
    bridge.certificate = "b" * 64
    with pytest.raises(ConnectionError):
        await device.async_initialize()
    assert device.trouble is not None
    assert device.trouble.told == ANOTHER_BRIDGE
    await device.async_shutdown()


async def test_a_device_still_knows_where_its_bridge_was(device: HueDevice) -> None:
    """Else a zone that did not stop there would never be stopped."""
    device.bridge_moved("127.0.0.2", "a" * 64)
    device.keep_to(hub_at("127.0.0.2", "a" * 64))
    assert device._known_bridge is not None
    assert device._known_bridge.earlier_addresses == {"127.0.0.1"}


async def test_an_address_set_by_hand_is_used_whoever_is_there(
    device: HueDevice, bridge: FakeBridge
) -> None:
    """Also one that LedFx had found itself before."""
    device.bridge_moved("127.0.0.2", "first")
    device.update_config({"ip_address": "127.0.0.3"})
    device.update_config({"ip_address": "127.0.0.2"})
    device.activate()
    await settle(device)
    assert set(bridge.insisted) == {("127.0.0.2", None)}


@pytest.mark.parametrize("elsewhere", ["127.0.0.1", "127.0.0.3"])
async def test_a_bridge_set_by_hand_gets_no_login_of_one_that_had_moved(
    device: HueDevice, bridge: FakeBridge, elsewhere: str
) -> None:
    device.bridge_moved("127.0.0.2", "first")
    device.activate()
    await settle(device)
    bridge.failing_stops = 2
    device.update_config({"ip_address": elsewhere, "username": "new-user"})
    await settle(device)
    await device.async_shutdown()

    asked_as_user = {
        action.bridge
        for action in bridge.zone_actions
        if action.application_key == "user"
    }
    assert asked_as_user == {"127.0.0.2"}
    assert set(bridge.insisted) == {("127.0.0.2", "first"), (elsewhere, None)}


async def test_a_zone_is_stopped_where_it_was_while_its_bridge_is_not_found(
    bridge: FakeBridge, senders: FakeSenders, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = await hue_with_a_zone_to_stop(bridge, monkeypatch, {})
    # Another bridge and back, with nothing found since: LedFx has no address.
    device.update_config({"ip_address": "other.local"})
    device.update_config({"ip_address": "bridge.local"})
    assert device.destination is None

    await device.async_shutdown()

    assert bridge.zone_actions[-1].action == "stop"
    assert bridge.zone_actions[-1].bridge == "127.0.0.2"


async def test_a_shutdown_stops_a_zone_where_its_bridge_is_now(
    bridge: FakeBridge, senders: FakeSenders, monkeypatch: pytest.MonkeyPatch
) -> None:
    moved = {"bridge.local": IPv4Address("127.0.0.3")}
    device = await hue_with_a_zone_to_stop(bridge, monkeypatch, moved)
    await device.resolve_address()

    await device.async_shutdown()

    assert bridge.zone_actions[-1].action == "stop"
    assert bridge.zone_actions[-1].bridge == "127.0.0.3"


async def hue_with_a_zone_to_stop(
    bridge: FakeBridge,
    monkeypatch: pytest.MonkeyPatch,
    found_from_now_on: Mapping[str, IPv4Address],
) -> HueDevice:
    """A Hue at bridge.local, 127.0.0.2, that is not in use any more and whose
    zone did not stop. From now on a lookup finds only what it is told."""
    found: dict[str, IPv4Address] = {"bridge.local": IPv4Address("127.0.0.2")}

    async def look_up(host: str) -> IPv4Address:
        if host not in found:
            raise OutputNotReady(f"{host} did not resolve")
        return found[host]

    monkeypatch.setattr("ledfx.devices.context.look_up", look_up)
    device = HueDevice(device_context(), config(ip_address="bridge.local"))
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    found.clear()
    found.update(found_from_now_on)
    return device


async def test_no_bridge_is_asked_while_its_address_is_unknown(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_found(host: str) -> IPv4Address:
        raise OutputNotReady(f"{host} did not resolve")

    monkeypatch.setattr("ledfx.devices.context.look_up", not_found)
    device = HueDevice(device_context(), unpaired_config())
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()
    assert bridge.requests == []


async def test_every_bridge_request_is_bounded_https(
    bridge: FakeBridge, senders: FakeSenders
) -> None:
    device = HueDevice(device_context(), unpaired_config())
    await device.async_initialize()
    device.activate()
    await settle(device)
    await device.async_shutdown()
    # The zone's start and stop too, not only pairing and discovery.
    assert bridge.actions() == ["start", "stop"]
    assert bridge.requests
    for request in bridge.requests:
        assert request.url.startswith("https://127.0.0.1/")
        connect, read = request.timeout
        assert 0 < connect <= 3.0 and 0 < read <= 5.0
        assert request.verify is False


def test_credentials_and_zone_metadata_persist_without_frontend_fields() -> None:
    model = config()
    properties = HueDevice.Config.model_json_schema()["properties"]
    for name in (
        "username",
        "clientkey",
        "hue_application_id",
        "entertainment_id",
        "channel_ids",
        "pixel_lights",
        "group_id",
    ):
        assert name not in properties
    stored = model.as_dict()
    assert stored["username"] == "user"
    assert stored["clientkey"] == "11" * 16
    assert stored["hue_application_id"] == "opaque-application"
    # Declared as a tuple, which Hue writes: stored JSON holds a list.
    assert stored["channel_ids"] == (7, 12)


async def test_bridge_errors_do_not_log_credentials(
    senders: FakeSenders, caplog: pytest.LogCaptureFixture
) -> None:
    device = HueDevice(device_context(), config(username="secret-user"))
    with (
        patch(
            "ledfx.devices.hue.requests.request",
            side_effect=requests.ConnectionError("https://127.0.0.1/api/secret-user"),
        ),
        caplog.at_level(logging.DEBUG),
    ):
        device.activate()
        await settle(device)
        await device.async_shutdown()
    assert "opening its output failed" in caplog.text
    assert "secret-user" not in caplog.text


@pytest.mark.parametrize(
    "bad", [None, "1.5", True, float("nan"), float("inf"), 10**309]
)
async def test_a_zone_with_a_non_numeric_channel_position_does_not_stream(
    bridge: FakeBridge,
    senders: FakeSenders,
    caplog: pytest.LogCaptureFixture,
    bad: object,
) -> None:
    bridge.channel_position = bad
    device = HueDevice(device_context(), config(entertainment_id=None))
    with caplog.at_level(logging.WARNING):
        device.activate()
        await settle(device)
    # A zone the bridge describes wrongly is a reply it cannot use.
    assert "did not answer its discovery" in caplog.text
    assert "start" not in bridge.actions()
    assert senders.built == []
    assert not device.online
    await device.async_shutdown()


@pytest.mark.parametrize("axis", ["x", "y", "z"])
async def test_a_non_numeric_position_on_any_axis_does_not_stream(
    bridge: FakeBridge,
    senders: FakeSenders,
    caplog: pytest.LogCaptureFixture,
    axis: str,
) -> None:
    bridge.channel_positions = {7: {"x": 0, "y": 0, "z": 0, axis: float("nan")}}
    device = HueDevice(device_context(), config(entertainment_id=None))
    with caplog.at_level(logging.WARNING):
        device.activate()
        await settle(device)
    assert "did not answer its discovery" in caplog.text
    assert senders.built == []
    await device.async_shutdown()


async def test_config_update_log_omits_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = HueDevice(device_context(), config())
    with caplog.at_level("INFO", logger="ledfx.devices"):
        device.update_config({"username": "secret-user", "clientkey": "ab" * 16})
    assert "clientkey" in caplog.text
    assert "secret-user" not in caplog.text
    assert "ab" * 16 not in caplog.text


@pytest.mark.parametrize("failure", ["http", "event"])
async def test_core_drains_owned_hue_work_after_earlier_shutdown_failure(
    device: HueDevice,
    bridge: FakeBridge,
    senders: FakeSenders,
    failure: str,
) -> None:
    device.activate()
    await settle(device)
    [sender] = senders.built
    order: list[str] = []
    devices = DeviceManager(fake_ledfx(), device_context())
    devices._objects = {"hue": device}

    async def drain_devices() -> None:
        await devices.async_shutdown_devices()
        order.append("devices")

    def flush_config() -> None:
        assert order == ["devices"]
        order.append("config")

    def stop_executor() -> None:
        assert bridge.actions() == ["start", "stop"]
        assert sender.closed
        assert streaming_to(device, senders) is None
        assert order == ["devices", "config"]
        order.append("executor")

    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.audio_device_monitor = None
    core._smtc_now_playing = core._mpris_now_playing = None
    core.audio_service = MagicMock(spec=AudioService)
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(
        async_shutdown_devices=AsyncMock(side_effect=drain_devices)
    )
    core.config_store = MagicMock(flush_sync=MagicMock(side_effect=flush_config))
    core.thread_executor = MagicMock(shutdown=MagicMock(side_effect=stop_executor))
    core.asset_work = MagicMock(spec=AssetWork)
    core.exit_code = None
    core.log_queue = MagicMock(spec=LogQueue)
    if failure == "http":
        # The real registry shutdown listener deactivates outputs synchronously,
        # queuing Hue work that the awaited hook must drain after HTTP fails.
        def shutdown_event(event: object) -> None:
            device.deactivate()

        core.events.fire_event.side_effect = shutdown_event
        core.http.stop.side_effect = RuntimeError("HTTP shutdown failure")
    else:
        core.events.fire_event.side_effect = RuntimeError("shutdown event failure")

    await core.async_stop(4)
    core.devices.async_shutdown_devices.assert_awaited_once_with()
    core.config_store.flush_sync.assert_called_once_with()
    core.thread_executor.shutdown.assert_called_once_with()
    core.loop.stop.assert_called_once_with()
    assert core.exit_code == 1
    assert order == ["devices", "config", "executor"]
    assert not device.is_active()


def hue_with_owner_virtual(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[HueDevice, MagicMock]:
    """A paired Hue on a core running the real VirtualManager, with one
    virtual, "owner", on both its channels and running an effect: the
    virtual activates the device. No render thread runs, so only the
    test sends frames. Returns the device and its core."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    device = HueDevice(context_of_core(core), config())
    device.__dict__["_id"] = "hue"
    core.devices = MagicMock()
    core.devices.is_kept_dark.return_value = False
    core.devices.values.return_value = [device]
    core.devices.get.side_effect = {"hue": device}.get
    core.devices.get_or_raise.return_value = device
    add_virtual(
        core,
        "owner",
        "Owner",
        [["hue", 0, 1, False]],
        effect={"type": "single_color", "config": {}},
    )
    return device, core


@pytest.mark.parametrize("remove", [False, True])
async def test_the_last_virtual_going_interrupts_a_pending_connect(
    bridge: FakeBridge,
    senders: FakeSenders,
    monkeypatch: pytest.MonkeyPatch,
    remove: bool,
) -> None:
    sender = FakeSender(blocked=True)
    senders.queued.append(sender)
    device, core = hue_with_owner_virtual(monkeypatch)
    try:
        assert await asyncio.to_thread(sender.entered.wait, 1)
        assert streaming_to(device, senders) is None
        if remove:
            core.virtuals.remove(VirtualIdStr("owner"))
        else:
            core.virtuals.set_runtime_active(VirtualIdStr("owner"), False)
        assert not device.is_active()
    finally:
        # Do not let an expected RED leave a blocked worker behind.
        sender.release.set()
    await settle(device)
    assert sender.closed
    assert bridge.actions() == ["start", "stop"]
    assert streaming_to(device, senders) is None
    stop_virtuals(core)
    await device.async_shutdown()


async def test_the_last_virtual_going_cancels_the_reopen_of_a_lost_stream(
    bridge: FakeBridge, senders: FakeSenders, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fast_retries(monkeypatch)
    sender = FakeSender()
    senders.queued.append(sender)
    device, core = hue_with_owner_virtual(monkeypatch)
    await settle(device)
    sender.failure = ConnectionError("lost transport")
    flush_and_wait(device, np.zeros((2, 3)))
    await settle(device)
    assert not device.online
    core.virtuals.set_runtime_active(VirtualIdStr("owner"), False)
    assert not device.is_active()
    # Past the supervisor's retry delays: nothing reopened.
    await asyncio.sleep(0.4)
    await settle(device)
    assert sender.closed
    assert bridge.actions() == ["start", "stop"]
    assert len(senders.built) == 1
    assert streaming_to(device, senders) is None
    stop_virtuals(core)
    await device.async_shutdown()


async def test_new_credentials_stream_with_their_own_application_id(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    # The DTLS identity is the application id of the username in use: a
    # cached one belongs to the old username.
    bridge.application_ids = {"user": "identity-of-user", "user2": "identity-of-user2"}
    device.activate()
    await settle(device)
    device.update_config({"username": "user2", "clientkey": "33" * 16})
    await settle(device)
    assert senders.psk_identities[-1] == b"identity-of-user2"
    device.deactivate()
    await settle(device)


async def test_a_new_zone_name_streams_to_that_zone(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    bridge.zone_names = ["Room", "Kitchen"]
    device.activate()
    await settle(device)
    assert senders.zones == [ZONE]
    device.update_config({"group_name": "Kitchen"})
    await settle(device)
    assert senders.zones == [ZONE, OTHER_ZONE]
    assert streaming_to(device, senders) is senders.built[-1]
    device.deactivate()
    await settle(device)


async def test_an_open_deactivated_while_an_earlier_zone_stops_starts_nothing(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    # A zone whose stop failed is stopped before the next start. If output
    # is no longer wanted once that stop succeeds, nothing starts.
    device.activate()
    await settle(device)
    bridge.failing_stops = 1
    device.deactivate()
    await settle(device)
    bridge.stop_entered.clear()
    bridge.hold_stop()
    device.activate()
    assert await asyncio.to_thread(bridge.stop_entered.wait, 2)
    device.deactivate()
    bridge.release_stop()
    await settle(device)
    assert bridge.actions() == ["start", "stop", "stop"]


async def test_a_bridge_that_does_not_answer_when_loaded_is_offline(
    bridge: FakeBridge,
) -> None:
    bridge.unanswered_paths = {"api/user"}
    device = HueDevice(device_context(), config())
    with pytest.raises(ConnectionError):
        await device.async_initialize()
    assert not device.online
    await device.async_shutdown()


async def test_a_bridge_that_does_not_answer_when_loaded_still_has_its_address(
    bridge: FakeBridge,
) -> None:
    # Its address is known, so adding the same bridge again is refused.
    bridge.unanswered_paths = {"api/user"}
    device = HueDevice(device_context(), config())
    with pytest.raises(ConnectionError):
        await device.async_initialize()
    assert device.destination == IPv4Address("127.0.0.1")
    await device.async_shutdown()


async def test_a_pairing_failure_from_a_replaced_bridge_leaves_it_online(
    bridge: FakeBridge,
) -> None:
    bridge.unanswered_paths = {"api/user"}
    bridge.hold_read("api/user")
    device = HueDevice(device_context(), config())
    loading = asyncio.create_task(device.async_initialize())
    assert await asyncio.to_thread(bridge.read_entered.wait, 2)
    # Moved while the old bridge's pairing check runs: that check's
    # failure says nothing about the new one.
    device.update_config({"ip_address": "127.0.0.2"})
    await settle(device)
    online_at_the_new_address = device.online
    bridge.release_read()
    with pytest.raises(ConnectionError):
        await loading
    assert device.online == online_at_the_new_address
    await device.async_shutdown()


async def test_a_hue_with_a_channel_count_but_no_channels_is_not_added(
    bridge: FakeBridge,
) -> None:
    # The client gave a channel count, but the zone was never discovered:
    # its channels and their positions are unknown.
    bridge.unanswered_paths = {"api/config"}
    device = HueDevice(
        device_context(), config(entertainment_id=None, channel_ids=None)
    )
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_a_hue_whose_zone_could_not_be_discovered_is_not_added(
    bridge: FakeBridge,
) -> None:
    # Paired, but the bridge did not answer its discovery: with no channel
    # count, its virtual could not be made.
    bridge.unanswered_paths = {"api/config"}
    device = HueDevice(device_context(), unpaired_config())
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_a_hue_whose_bridge_address_does_not_resolve_is_not_added(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*args: object) -> IPv4Address:
        raise OutputNotReady("bridge.local does not resolve")

    monkeypatch.setattr("ledfx.devices.context.look_up", fail)
    device = HueDevice(device_context(), unpaired_config())
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_discovering_the_zone_when_added_is_no_failure(
    bridge: FakeBridge, caplog: pytest.LogCaptureFixture
) -> None:
    # Storing the zone reopens any output: that must not count as
    # superseding the discovery that found it.
    device = HueDevice(device_context(), unpaired_config())
    with caplog.at_level(logging.INFO, logger="ledfx.devices"):
        await device.async_initialize()
    assert device.pixel_count == 2
    assert "not discovered" not in caplog.text
    await device.async_shutdown()


async def test_the_refresh_rate_is_set_only_when_the_zone_is_first_discovered(
    bridge: FakeBridge, senders: FakeSenders
) -> None:
    added = HueDevice(device_context(), unpaired_config())
    await added.async_initialize()
    assert added.config.refresh_rate == 30
    await added.async_shutdown()

    # The user's own rate stays when the zone is discovered again.
    own_rate = config(refresh_rate=60).refresh_rate
    assert own_rate != 30
    device = HueDevice(device_context(), config(refresh_rate=60))
    bridge.zone_names = ["Room", "Kitchen"]
    device.activate()
    await settle(device)
    device.update_config({"group_name": "Kitchen"})
    await settle(device)
    assert senders.zones[-1] == OTHER_ZONE
    assert device.config.refresh_rate == own_rate
    device.deactivate()
    await settle(device)


@pytest.mark.parametrize("malformed", ["zone without data", "zone action list"])
async def test_a_malformed_bridge_reply_is_not_ready_not_a_bug(
    bridge: FakeBridge,
    senders: FakeSenders,
    caplog: pytest.LogCaptureFixture,
    malformed: str,
) -> None:
    if malformed == "zone without data":
        bridge.zone_without_data = True
    else:
        bridge.zone_actions_answer_a_list = True
    device = HueDevice(device_context(), config(entertainment_id=None))
    with caplog.at_level(logging.WARNING):
        device.activate()
        await settle(device)
    assert not device.online and senders.built == []
    warnings = [
        record for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert warnings, "the failure is warned about"
    assert all(record.exc_info is None for record in warnings), "not as a bug"
    await device.async_shutdown()


async def test_a_keepalive_that_fails_unexpectedly_reopens_the_stream(
    bridge: FakeBridge, senders: FakeSenders, caplog: pytest.LogCaptureFixture
) -> None:
    senders.queued.append(FakeSender(keepalive_failure=RuntimeError("a bug")))
    device = HueDevice(device_context(), config())
    with caplog.at_level(logging.ERROR):
        device.activate()
        async with asyncio.timeout(REOPEN_TIMEOUT_S):
            while len(senders.built) < 2:
                await asyncio.sleep(0.01)
        await settle(device)
    assert senders.built[0].closed
    assert streaming_to(device, senders) is senders.built[1]
    assert "a bug" in caplog.text
    device.deactivate()
    await settle(device)


# Entertainment-area positions as the bridge reports them, keyed by channel id.
# Channels are numbered in the order lights were added, not by layout.
POSITIONS = {
    "0": [0.8, 0.0, 0.0],  # right
    "1": [-0.8, 0.0, 0.0],  # left
    "2": [0.0, 0.5, 0.0],  # middle, further along y
    "3": [0.0, -0.5, 0.0],  # middle, nearer along y
}
WITHOUT_CHANNEL_2 = {k: v for k, v in POSITIONS.items() if k != "2"}


def channel_order(**changes: object) -> tuple[int, ...]:
    four_lights: dict[str, object] = {
        "pixel_count": 4,
        "channel_ids": [0, 1, 2, 3],
        "pixel_lights": POSITIONS,
    }
    device = HueDevice(MagicMock(), config(**(four_lights | changes)))
    return device._channel_ids()


NEW_DEVICE = {"name": "Hue", "ip_address": "127.0.0.1", "group_name": "Room"}


def test_new_devices_default_to_position_order() -> None:
    assert HueDevice.Config.model_validate(NEW_DEVICE).pixel_order == "position"


def test_existing_zones_keep_channel_order_on_upgrade() -> None:
    # A device saved before pixel_order existed has an entertainment_id but no
    # pixel_order: it must keep the bridge order it has always streamed in.
    assert channel_order() == (0, 1, 2, 3)
    saved = HueDevice.Config.model_validate(
        {**NEW_DEVICE, "entertainment_id": ZONE, "pixel_lights": POSITIONS}
    )
    assert saved.pixel_order == "channel"
    # Once saved, the choice is explicit and survives a reload unchanged.
    assert HueDevice.Config.model_validate(saved.as_dict()).pixel_order == "channel"


@pytest.mark.parametrize("choice", ["channel", "position"])
def test_explicit_pixel_order_always_wins(choice: str) -> None:
    for data in (NEW_DEVICE, {**NEW_DEVICE, "entertainment_id": ZONE}):
        assert (
            HueDevice.Config.model_validate({**data, "pixel_order": choice}).pixel_order
            == choice
        )


async def test_new_device_keeps_position_order_after_discovery() -> None:
    # Discovery stores entertainment_id on a brand-new device; that must not
    # flip it to channel order, because pixel_order is already set by then.
    device = HueDevice(device_context(), HueDevice.Config.model_validate(NEW_DEVICE))
    device.update_config(
        {
            "entertainment_id": ZONE,
            "pixel_count": 4,
            "channel_ids": [0, 1, 2, 3],
            "pixel_lights": POSITIONS,
        }
    )
    assert device.config.pixel_order == "position"
    assert device._channel_ids() == (1, 3, 2, 0)
    await device.async_shutdown()


async def test_a_new_hue_streams_its_discovered_lights_by_position(
    bridge: FakeBridge, senders: FakeSenders
) -> None:
    # Discovery from the bridge, end to end: channel 7 is on the right and
    # channel 12 on the left, so the stream sends 12 first.
    bridge.channel_positions = {
        7: {"x": 0.5, "y": 0, "z": 0},
        12: {"x": -0.5, "y": 0, "z": 0},
    }
    device = HueDevice(device_context(), config(entertainment_id=None))
    assert device.config.pixel_order == "position"
    device.activate()
    await settle(device)
    assert device.config.as_dict()["entertainment_id"] == ZONE
    assert device.config.pixel_order == "position"
    assert senders.channel_ids == [(12, 7)]
    device.deactivate()
    await settle(device)
    await device.async_shutdown()


async def test_partial_update_keeps_channel_order_on_upgraded_device() -> None:
    # An upgraded device has no stored pixel_order. update_config merges a
    # partial change onto the stored config, so an unrelated key must not
    # re-derive the order and move the device off its bridge order.
    device = HueDevice(
        device_context(),
        HueDevice.Config.model_validate(
            {
                **NEW_DEVICE,
                "entertainment_id": ZONE,
                "pixel_count": 4,
                "channel_ids": [0, 1, 2, 3],
                "pixel_lights": POSITIONS,
            }
        ),
    )
    assert device.config.pixel_order == "channel"
    device.update_config({"udp_port": 2101})
    assert device.config.udp_port == 2101
    assert device.config.pixel_order == "channel"
    assert device._channel_ids() == (0, 1, 2, 3)
    await device.async_shutdown()


@pytest.mark.parametrize("entertainment_id", [None, ""])
def test_unpaired_devices_default_to_position_order(
    entertainment_id: str | None,
) -> None:
    # A device that never discovered a zone has no working order to preserve,
    # so an empty entertainment_id must not count as an upgraded device.
    saved = HueDevice.Config.model_validate(
        {**NEW_DEVICE, "entertainment_id": entertainment_id}
    )
    assert saved.pixel_order == "position"


@pytest.mark.parametrize(
    ("stored", "expected_order", "expected_channels"),
    [
        # Saved before pixel_order existed: stays on bridge order.
        ({"entertainment_id": ZONE}, "channel", (0, 1, 2, 3)),
        # Saved with an explicit choice: kept.
        (
            {"entertainment_id": ZONE, "pixel_order": "position"},
            "position",
            (1, 3, 2, 0),
        ),
        ({"entertainment_id": ZONE, "pixel_order": "channel"}, "channel", (0, 1, 2, 3)),
        # Added but never paired: sorts by position.
        ({}, "position", (1, 3, 2, 0)),
    ],
)
async def test_saved_devices_load_through_the_registry_with_their_order(
    stored: dict[str, object],
    expected_order: str,
    expected_channels: tuple[int, ...],
) -> None:
    # The startup path: a raw config.json device entry goes through the real
    # manager (DeviceEntry -> DeviceManager.create_from_config -> create).
    entry = {
        "id": "hue-room",
        "type": "hue",
        "config": {
            **NEW_DEVICE,
            "pixel_count": 4,
            "channel_ids": [0, 1, 2, 3],
            "pixel_lights": POSITIONS,
            **stored,
        },
    }
    core = fake_ledfx({"devices": [entry]})
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    core.devices = registry = DeviceManager(core, context_of_core(core))
    registry.create_from_config(core.config.devices)

    device = registry.get_device("hue-room")
    assert isinstance(device, HueDevice)
    assert device.config.pixel_order == expected_order
    assert device._channel_ids() == expected_channels
    await DeviceManager.async_shutdown_devices(registry)


def test_position_order_sorts_left_to_right_then_by_depth() -> None:
    assert channel_order(pixel_order="position") == (1, 3, 2, 0)


def test_position_order_breaks_exact_ties_by_channel() -> None:
    same = [0.0, 0.0, 0.0]
    assert channel_order(
        pixel_order="position",
        channel_ids=[5, 2, 9],
        pixel_count=3,
        pixel_lights={"5": same, "2": same, "9": same},
    ) == (2, 5, 9)


def test_position_order_sorts_by_height_last() -> None:
    assert channel_order(
        pixel_order="position",
        channel_ids=[0, 1],
        pixel_count=2,
        pixel_lights={"0": [0.0, 0.0, 1.0], "1": [0.0, 0.0, -1.0]},
    ) == (1, 0)


def test_position_order_sorts_by_depth_before_height() -> None:
    """Two lights at the same x: y decides, though z would order them the
    other way."""
    assert channel_order(
        pixel_order="position",
        channel_ids=[0, 1],
        pixel_count=2,
        pixel_lights={"0": [0.0, 1.0, -1.0], "1": [0.0, -1.0, 1.0]},
    ) == (1, 0)


@pytest.mark.parametrize(
    "pixel_lights",
    [
        None,
        {"0": [0.8, 0.0, 0.0], "1": [-0.8, 0.0, 0.0]},  # channel 2 missing
        {**POSITIONS, "2": [0.0, 0.5]},  # wrong arity
        {**POSITIONS, "2": [0.0, float("nan"), 0.0]},
    ],
)
def test_position_order_keeps_bridge_order_without_usable_positions(
    pixel_lights: object,
) -> None:
    changes: dict[str, object] = {"pixel_order": "position"}
    if pixel_lights is not None:
        changes["pixel_lights"] = pixel_lights
    device = HueDevice(
        MagicMock(),
        config(pixel_count=3, channel_ids=[0, 1, 2], **changes),
    )
    assert device._channel_ids() == (0, 1, 2)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_position_order_keeps_bridge_order_for_an_unusable_value_on_any_axis(
    axis: int, bad: object
) -> None:
    point: list[object] = [0.0, 0.5, 0.0]
    point[axis] = bad
    assert channel_order(
        pixel_order="position", pixel_lights={**POSITIONS, "2": point}
    ) == (0, 1, 2, 3)


@pytest.mark.parametrize(
    "point",
    [
        [None, 0.0, 0.0],
        [0.0, "1.5", 0.0],
        [0.0, 0.0, True],
        [10**309, 0.0, 0.0],
        "0,0,0",
        None,
    ],
)
def test_the_config_refuses_a_position_that_is_not_all_numbers(point: object) -> None:
    # Without strict floats, true would load as 1.0 and "1.5" as 1.5, and be
    # sorted as coordinates.
    with pytest.raises(ValueError):
        config(pixel_order="position", pixel_lights={"7": point, "12": [0.0, 0.0, 0.0]})


def test_position_order_fallback_warns_once_per_device(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = HueDevice(
        MagicMock(),
        config(
            pixel_count=4,
            channel_ids=[0, 1, 2, 3],
            pixel_lights=WITHOUT_CHANNEL_2,
            pixel_order="position",
        ),
    )
    with caplog.at_level("WARNING", logger="ledfx.devices.hue"):
        assert device._channel_ids() == (0, 1, 2, 3)
        assert device._channel_ids() == (0, 1, 2, 3)
    warnings = [r for r in caplog.records if "no usable light positions" in r.message]
    assert len(warnings) == 1


@pytest.mark.parametrize(
    ("pixel_order", "pixel_lights"),
    [("position", POSITIONS), ("channel", WITHOUT_CHANNEL_2)],
)
def test_no_fallback_warning_when_positions_are_used_or_not_wanted(
    caplog: pytest.LogCaptureFixture, pixel_order: str, pixel_lights: object
) -> None:
    with caplog.at_level("WARNING", logger="ledfx.devices.hue"):
        channel_order(pixel_order=pixel_order, pixel_lights=pixel_lights)
    assert "no usable light positions" not in caplog.text


def test_position_order_accepts_integer_positions() -> None:
    assert channel_order(
        pixel_order="position",
        channel_ids=[0, 1, 2],
        pixel_count=3,
        pixel_lights={"0": [1, 0, 0], "1": [-1, 0, 0], "2": [0, 0, 0]},
    ) == (1, 2, 0)


def test_position_order_applies_to_legacy_configs_without_channel_ids() -> None:
    device = HueDevice(
        MagicMock(),
        HueDevice.Config.model_validate(
            {
                "name": "Hue",
                "ip_address": "127.0.0.1",
                "group_name": "Room",
                "pixel_count": 4,
                "pixel_lights": POSITIONS,
                "pixel_order": "position",
            }
        ),
    )
    assert device._channel_ids() == (1, 3, 2, 0)


def test_without_channels_and_positions_there_is_nothing_to_stream_to() -> None:
    with pytest.raises(ValueError):
        channel_order(channel_ids=None, pixel_lights=None)


def test_unknown_pixel_order_is_rejected() -> None:
    with pytest.raises(ValueError):
        config(pixel_order="random")


async def test_changing_pixel_order_reopens_with_sorted_channels(
    device: HueDevice, bridge: FakeBridge, senders: FakeSenders
) -> None:
    bridge.channel_positions = {
        7: {"x": 0.5, "y": 0, "z": 0},
        12: {"x": -0.5, "y": 0, "z": 0},
    }
    device.activate()
    await settle(device)
    # The fixture's device was saved with a zone: it keeps bridge order.
    assert device.config.pixel_order == "channel"
    assert senders.channel_ids == [(7, 12)]

    device.update_config({"pixel_order": "position"})
    await settle(device)
    assert senders.built[0].closed
    assert senders.channel_ids == [(7, 12), (12, 7)]
    assert streaming_to(device, senders) is senders.built[1]
    device.deactivate()
    await settle(device)
