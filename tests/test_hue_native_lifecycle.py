"""Hue streaming on the device output lifecycle: the zone and the DTLS
stream, and the bounded HTTPS control plane. A fake bridge stands in for
requests.request, and fake senders for HueSender."""

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address
from json import dumps
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import requests
from ledfx_senders.frames import Frame

from ledfx.configuration.fields import VirtualIdStr
from ledfx.core import LedFxCore
from ledfx.devices import DeviceManager
from ledfx.devices.hue import HueDevice
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.log_queue import LogQueue
from ledfx.virtuals import Virtual
from tests.test_utilities.device_output import (
    device_core,
    settle,
    use_fast_retries,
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
        self.zone_names = ["Room"]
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
        self.requests: list[BridgeRequest] = []
        # How many zone stops fail (time out) before one succeeds.
        self.failing_stops = 0
        # Zone actions are answered with errors, or refused (HTTP 403).
        self.reject_zone_actions = False
        self.refuse_zone_actions = False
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
    ) -> requests.Response:
        self.request_threads.append(threading.get_ident())
        self.requests.append(BridgeRequest(method, url, timeout, verify))
        host = url.split("/")[2]
        path = "/".join(url.split("/")[3:])
        key = headers.get("hue-application-key")
        if method == "PUT":
            assert json is not None
            return self._zone_action(host, key, path, str(json["action"]))
        if method == "POST":
            return self._pair()
        self.reads.append((path, key))
        if path == self.held_path:
            self.read_entered.set()
            assert self._read_released.wait(3), "the test did not release the read"
        if path in self.unanswered_paths:
            raise requests.ConnectTimeout("bounded read")
        return self._read(path, key)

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
        if self.refuse_zone_actions:
            return reply({}, status=403)
        if self.reject_zone_actions:
            return reply({"errors": [{"description": "zone in use"}]})
        if action == "stop" and self.failing_stops > 0:
            self.failing_stops -= 1
            raise requests.ConnectTimeout("bounded stop")
        return reply({"errors": []})

    def _pair(self) -> requests.Response:
        if not self.link_button_pressed:
            return reply([{"error": {"description": "link button not pressed"}}])
        return reply([{"success": {"username": "paired", "clientkey": "22" * 16}}])

    def _read(self, path: str, key: str | None) -> requests.Response:
        if path == "api/config":
            return reply({"swversion": "1948086000"})
        if path == "auth/v1":
            identity = self.application_ids.get(key or "", "opaque-discovered")
            return reply({}, headers={"hue-application-id": identity})
        if path == "clip/v2/resource/entertainment_configuration":
            zones = [
                {"id": zone_id(name), "id_v1": "/groups/1", "metadata": {"name": name}}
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
                    "position": {"x": 0, "y": self.channel_position, "z": 0},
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
    device.flush(np.zeros((2, 3)))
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
    with patch("ledfx.devices.hue.requests.request", side_effect=fake.request):
        yield fake


@pytest.fixture
def senders() -> Iterator[FakeSenders]:
    fake = FakeSenders()
    with patch("ledfx.devices.hue.HueSender", side_effect=fake):
        yield fake


@pytest.fixture
async def device(bridge: FakeBridge, senders: FakeSenders) -> AsyncIterator[HueDevice]:
    """A paired Hue, on the test's running loop."""
    hue = HueDevice(device_core(), config())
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


@pytest.mark.parametrize("refusal", ["errors", "forbidden"])
async def test_a_refused_zone_start_waits_for_a_config_change(
    bridge: FakeBridge,
    senders: FakeSenders,
    refusal: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    device = HueDevice(device_core(), config())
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
    assert not device.online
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
    await asyncio.sleep(0.25)
    assert first.service_threads
    first.failure = ConnectionError("idle transport loss")
    await asyncio.sleep(0.5)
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
    await asyncio.sleep(0.25)
    [sender] = senders.built
    assert sender.service_threads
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
    await asyncio.sleep(0.25)
    assert len(second.service_threads) > calls, "the old stream must not stop it"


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
    device = HueDevice(device_core(), unpaired_config())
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
    device = HueDevice(device_core(), config())
    await device.async_initialize()
    assert device.online and not device.is_active()
    await device.async_shutdown()


async def test_revoked_credentials_pair_again(bridge: FakeBridge) -> None:
    bridge.revoked_usernames = {"user"}
    device = HueDevice(device_core(), config())
    await device.async_initialize()
    stored = device.config.as_dict()
    assert stored["username"] == "paired"
    assert stored["clientkey"] == "22" * 16
    # Discovered again, for the new username.
    assert stored["hue_application_id"] == "opaque-discovered"
    assert ("auth/v1", "paired") in bridge.reads
    await device.async_shutdown()


async def test_a_hue_whose_zone_is_missing_cannot_be_added(bridge: FakeBridge) -> None:
    bridge.zone_names = []
    device = HueDevice(device_core(), unpaired_config())
    with pytest.raises(ValueError, match="Entertainment zone"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_pairing_failure_destroys_unsaved_registry_entry(
    bridge: FakeBridge,
) -> None:
    bridge.link_button_pressed = False
    core = MagicMock()
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    registry = MagicMock()
    registry._ledfx = core
    registry.get_class.return_value = HueDevice
    core.devices = registry
    registry.values.return_value = list[HueDevice]()
    device = HueDevice(core, unpaired_config())
    device.__dict__["_id"] = "new"
    registry.create.return_value = device
    with pytest.raises(ValueError, match="Link Button"):
        await DeviceManager.add_new_device(
            registry,
            "hue",
            {"name": "new", "ip_address": "127.0.0.1", "group_name": "Room"},
        )
    registry.destroy.assert_called_once_with(device.id)
    core.config.devices.append.assert_not_called()


async def test_an_unresolved_bridge_address_is_logged(
    device: HueDevice,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fail(*args: object) -> IPv4Address:
        raise OutputNotReady("bridge.local does not resolve")

    monkeypatch.setattr("ledfx.devices.look_up", fail)
    with caplog.at_level(logging.WARNING):
        await device.resolve_address()
    assert not device.online
    assert "bridge.local does not resolve" in caplog.text


async def test_every_bridge_request_is_bounded_https(
    bridge: FakeBridge, senders: FakeSenders
) -> None:
    device = HueDevice(device_core(), unpaired_config())
    await device.async_initialize()
    device.activate()
    await settle(device)
    await device.async_shutdown()
    # The zone's start and stop too, not only pairing and discovery.
    assert bridge.actions() == ["start", "stop"]
    assert bridge.requests
    for request in bridge.requests:
        assert request.url.startswith("https://127.0.0.1/")
        assert request.timeout == (3.0, 5.0)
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
    device = HueDevice(device_core(), config(username="secret-user"))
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


@pytest.mark.parametrize("bad", [None, "1.5", True, float("nan"), float("inf")])
async def test_a_zone_with_a_non_numeric_channel_position_does_not_stream(
    bridge: FakeBridge,
    senders: FakeSenders,
    caplog: pytest.LogCaptureFixture,
    bad: object,
) -> None:
    bridge.channel_position = bad
    device = HueDevice(device_core(), config(entertainment_id=None))
    with caplog.at_level(logging.WARNING):
        device.activate()
        await settle(device)
    # A zone the bridge describes wrongly is a reply it cannot use.
    assert "did not answer its discovery" in caplog.text
    assert "start" not in bridge.actions()
    assert senders.built == []
    assert not device.online
    await device.async_shutdown()


async def test_config_update_log_omits_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = HueDevice(device_core(), config())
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
    registry = MagicMock()
    registry.values.return_value = [device]

    async def drain_devices() -> None:
        await DeviceManager.async_shutdown_devices(registry)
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
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(
        async_shutdown_devices=AsyncMock(side_effect=drain_devices)
    )
    core.config_store = MagicMock(flush_sync=MagicMock(side_effect=flush_config))
    core.thread_executor = MagicMock(shutdown=MagicMock(side_effect=stop_executor))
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
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    device = HueDevice(core, config())
    device.__dict__["_id"] = "hue"
    core.devices = MagicMock()
    core.devices.values.return_value = [device]
    core.devices.get.side_effect = {"hue": device}.get
    add_virtual(
        core,
        "owner",
        "Owner",
        [["hue", 0, 1, False]],
        effect={"type": "singleColor", "config": {}},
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
    device.flush(np.zeros((2, 3)))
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
    device = HueDevice(device_core(), config())
    with pytest.raises(ConnectionError):
        await device.async_initialize()
    assert not device.online
    await device.async_shutdown()


async def test_a_bridge_that_does_not_answer_when_loaded_still_has_its_address(
    bridge: FakeBridge,
) -> None:
    # Its address is known, so adding the same bridge again is refused.
    bridge.unanswered_paths = {"api/user"}
    device = HueDevice(device_core(), config())
    with pytest.raises(ConnectionError):
        await device.async_initialize()
    assert device.destination == IPv4Address("127.0.0.1")
    await device.async_shutdown()


async def test_a_pairing_failure_from_a_replaced_bridge_leaves_it_online(
    bridge: FakeBridge,
) -> None:
    bridge.unanswered_paths = {"api/user"}
    bridge.hold_read("api/user")
    device = HueDevice(device_core(), config())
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
    device = HueDevice(device_core(), config(entertainment_id=None, channel_ids=None))
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_a_hue_whose_zone_could_not_be_discovered_is_not_added(
    bridge: FakeBridge,
) -> None:
    # Paired, but the bridge did not answer its discovery: with no channel
    # count, its virtual could not be made.
    bridge.unanswered_paths = {"api/config"}
    device = HueDevice(device_core(), unpaired_config())
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_a_hue_whose_bridge_address_does_not_resolve_is_not_added(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*args: object) -> IPv4Address:
        raise OutputNotReady("bridge.local does not resolve")

    monkeypatch.setattr("ledfx.devices.look_up", fail)
    device = HueDevice(device_core(), unpaired_config())
    with pytest.raises(ValueError, match="discover"):
        await device.async_initialize()
    await device.async_shutdown()


async def test_discovering_the_zone_when_added_is_no_failure(
    bridge: FakeBridge, caplog: pytest.LogCaptureFixture
) -> None:
    # Storing the zone reopens any output: that must not count as
    # superseding the discovery that found it.
    device = HueDevice(device_core(), unpaired_config())
    with caplog.at_level(logging.INFO, logger="ledfx.devices"):
        await device.async_initialize()
    assert device.pixel_count == 2
    assert "not discovered" not in caplog.text
    await device.async_shutdown()


async def test_the_refresh_rate_is_set_only_when_the_zone_is_first_discovered(
    bridge: FakeBridge, senders: FakeSenders
) -> None:
    added = HueDevice(device_core(), unpaired_config())
    await added.async_initialize()
    assert added.config.refresh_rate == 30
    await added.async_shutdown()

    # The user's own rate stays when the zone is discovered again.
    own_rate = config(refresh_rate=60).refresh_rate
    assert own_rate != 30
    device = HueDevice(device_core(), config(refresh_rate=60))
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
    device = HueDevice(device_core(), config(entertainment_id=None))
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
    device = HueDevice(device_core(), config())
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
