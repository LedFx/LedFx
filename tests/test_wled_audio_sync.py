"""Sound for WLED: whom LedFx tells what it hears, when, and when it is quiet.

Everything stays on loopback: the network that LedFx finds is 127.0.0.1's."""

import asyncio
import copy
import errno
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Iterator,
)
from contextlib import asynccontextmanager
from ipaddress import IPv4Address, IPv4Interface
from itertools import groupby
from unittest.mock import MagicMock

import numpy as np
import psutil
import pytest

from ledfx import wled_audio_reactive
from ledfx.configuration.fields import DeviceId
from ledfx.configuration.models import IntegrationEntry
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.melbank import MIC_RATE
from ledfx.errors import Conflict, NotFound, NotReady
from ledfx.events import (
    Event,
    Events,
    GlobalPauseEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.integrations import IntegrationManager, Status, wled_audio_sync
from ledfx.integrations.wled_audio_sync import (
    ChosenWled,
    WledAudioSync,
    WledState,
    _Destination,
    _Sender,
)
from ledfx.trouble import Trouble, TroubleCode
from ledfx.utils import WLED
from ledfx.wled_audio_reactive import LockedWithPin, Reading, SettingChange, WledSetUp
from ledfx.wled_sound import SILENCE, WLED_SOUND_GROUP, _packet
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_portaudio import (
    FakePortAudio,
    open_devices,
    portaudio,
)
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.stand_in_wled import StandInWled, on_loopback
from tests.test_utilities.waiting import until
from tests.test_utilities.wled_receiver import WledReceiver

__all__ = ["portaudio"]  # a fixture

LOOPBACK = IPv4Interface("127.0.0.1/8")
BLOCK = MIC_RATE // 60
BLOCK_SECONDS = 1 / 60


@pytest.fixture(autouse=True)
def in_a_hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledfx.sound_watch.SOUND_HOLDS_SECONDS", 0.15)
    monkeypatch.setattr("ledfx.effects.audio.STREAM_IDLE_SECONDS", 0.1)
    monkeypatch.setattr(wled_audio_sync, "LOOK_AGAIN_SECONDS", 0.05)
    monkeypatch.setattr(wled_audio_sync, "ASK_AGAIN_SECONDS", 0.05)
    monkeypatch.setattr(wled_audio_sync, "HEARS_WITHIN_SECONDS", 0.1)
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_BETWEEN_LOOKS", 0.02)
    monkeypatch.setattr(wled_audio_sync, "OTHER_SENDS_AFTER_SECONDS", 0.2)
    monkeypatch.setattr(wled_audio_sync, "OTHER_GONE_AFTER_SECONDS", 0.5)


@pytest.fixture(autouse=True)
def networks(monkeypatch: pytest.MonkeyPatch) -> list[IPv4Interface]:
    """Those that LedFx is on."""
    networks = [LOOPBACK]
    monkeypatch.setattr(wled_audio_sync, "own_networks", lambda: networks)
    return networks


@pytest.fixture
def port() -> int:
    return port_of_its_own()


@pytest.fixture
def wled(port: int) -> Iterator[WledReceiver]:
    wled = WledReceiver(port)
    yield wled
    wled.close()


@pytest.fixture
async def core(
    portaudio: FakePortAudio, port: int, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[MagicMock]:
    """With one that is switched off."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.events = Events(core)
    core.thread_executor = None
    core.config.integrations.append(
        IntegrationEntry(
            id="sound",
            type="wled_audio_sync",
            active=False,
            config={"name": "Sound", "port": port},
        )
    )
    real_devices(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()
    await core.audio_service.close()


@pytest.fixture
async def shelf(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[StandInWled]:
    """A WLED on loopback, that LedFx has as the device "shelf"."""
    wled = StandInWled()
    async with on_loopback(wled, monkeypatch):
        add_wled(core, "shelf")
        yield wled


def add_wled(core: MagicMock, device_id: str, address: str = "127.0.0.1") -> None:
    core.devices.create(
        id=DeviceId(device_id),
        type="wled",
        config={"name": device_id.title(), "ip_address": address},
        context=context_of_core(core),
    )


def told_of(core: MagicMock, device_id: str = "shelf") -> ChosenWled:
    return next(w for w in running(core).chosen_wleds() if w.device_id == device_id)


async def until_state(core: MagicMock, state: WledState) -> ChosenWled:
    await until(lambda: told_of(core).state == state)
    return told_of(core)


def running(core: MagicMock) -> WledAudioSync:
    return core.integrations.get("sound")


async def until_it_rests(
    monkeypatch: pytest.MonkeyPatch, *events: asyncio.Event
) -> None:
    """From now on it looks (_look_now) and asks (_ask_now) again only when something
    wakes it, and it is in the middle of neither."""
    waiting: list[asyncio.Event] = []
    really_wait = wled_audio_sync._wait_for

    async def wait_long(event: asyncio.Event, seconds: float) -> None:
        waiting.append(event)
        await really_wait(event, 60)
        waiting.remove(event)

    monkeypatch.setattr(wled_audio_sync, "_wait_for", wait_long)
    await until(
        lambda: all(event in waiting and not event.is_set() for event in events)
    )


def states_told(core: MagicMock) -> list[WledState]:
    """What it says of the shelf whenever a notice tells that it changed, from now on.
    A state can be there before its notice, and another change can have one between."""
    states: list[WledState] = []

    def note(event: ResourceChangedEvent) -> None:
        if (event.resource, event.id) == (Resource.INTEGRATION, "sound"):
            states.append(told_of(core).state)

    core.events.add_listener(note, Event.RESOURCE_CHANGED)
    return states


async def switch_on(core: MagicMock, **settings: object) -> None:
    if settings:
        config = {**running(core).config.as_dict(), **settings}
        await core.integrations.update("sound", config)
    await core.integrations.set_active("sound", True)
    await until(
        lambda: running(core).status == Status.CONNECTED or trouble(core) is not None
    )
    if running(core)._audio is not None:
        await until(AudioInputSource.stream_active)  # a thread opens it


def trouble(core: MagicMock) -> Trouble | None:
    return running(core).trouble


async def hear(core: MagicMock, level: float, seconds: float) -> None:
    """The input sends blocks this loud."""
    block = level * np.sin(2 * np.pi * 440 * np.arange(BLOCK) / MIC_RATE)
    for _ in range(round(seconds / BLOCK_SECONDS)):
        source = core.audio_service.source
        source._audio_sample_callback(block.astype(np.float32), BLOCK, None, None)
        await asyncio.sleep(BLOCK_SECONDS)


async def music(core: MagicMock, seconds: float = 0.2) -> None:
    await hear(core, 0.5, seconds)


async def silence(core: MagicMock, seconds: float) -> None:
    await hear(core, 0.0, seconds)


@asynccontextmanager
async def meanwhile(sound: Coroutine[None, None, None]) -> AsyncGenerator[None, None]:
    """It must last longer than the test needs on a slow machine, and ends with it."""
    playing = asyncio.create_task(sound)
    try:
        yield
        assert not playing.done()
    finally:
        playing.cancel()
        await asyncio.wait([playing])


async def says_no_more(wled: WledReceiver) -> None:
    """LedFx tells the WLED three times of the silence, and sends nothing after that."""
    await until(lambda: [heard.is_silence() for heard in wled.heard[-3:]] == [True] * 3)
    wled.forget()
    await asyncio.sleep(0.2)
    assert wled.heard == []


def hears_music(wled: WledReceiver) -> bool:
    return any(heard.volume_raw > 200 for heard in wled.heard)


async def test_all_wleds_in_the_network_hear_the_sound(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    assert running(core).status == Status.CONNECTED

    await music(core)

    assert len(wled.heard) >= 4
    assert hears_music(wled)


async def test_only_the_chosen_ones_hear_it(
    core: MagicMock, wled: WledReceiver, port: int, shelf: StandInWled
) -> None:
    chosen = WledReceiver(port, address="127.0.0.1")
    try:
        await switch_on(core, send_to="chosen", device_ids=["shelf"])
        await music(core)
        assert len(chosen.heard) >= 4
        assert wled.heard == []
    finally:
        chosen.close()


async def test_with_none_chosen_it_sends_to_none_and_says_so(
    core: MagicMock, wled: WledReceiver, portaudio: FakePortAudio
) -> None:
    await switch_on(core, send_to="chosen")
    told = trouble(core)
    assert told is not None
    assert (told.code, told.reason) == (
        TroubleCode.SETTINGS,
        "No WLED is chosen, so LedFx sends to none.",
    )
    assert running(core).status == Status.DISCONNECTED
    assert open_devices(portaudio) == []


async def test_the_input_is_open_only_while_it_is_switched_on(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    assert open_devices(portaudio) == []
    await switch_on(core)
    assert open_devices(portaudio) == ["mic"]
    await core.integrations.set_active("sound", False)
    await until(lambda: open_devices(portaudio) == [])


async def test_the_input_stays_closed_without_anybody_to_send_to(
    core: MagicMock, portaudio: FakePortAudio, networks: list[IPv4Interface]
) -> None:
    networks.clear()
    await switch_on(core)
    assert open_devices(portaudio) == []
    told = trouble(core)
    assert told is not None
    assert (told.code, told.reason) == (
        TroubleCode.LOCAL,
        "This computer is on no network.",
    )

    networks.append(LOOPBACK)
    await until(lambda: running(core).status == Status.CONNECTED)
    assert trouble(core) is None
    await until(lambda: open_devices(portaudio) == ["mic"])

    networks.clear()
    await until(lambda: open_devices(portaudio) == [])


async def test_nothing_is_sent_before_there_is_sound(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    await silence(core, 0.3)
    assert wled.heard == []


async def test_a_silence_is_told_and_then_nothing_until_there_is_sound(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    await music(core)

    async with meanwhile(silence(core, 60)):
        await says_no_more(wled)
    assert wled.heard == []

    await music(core)
    assert hears_music(wled)


async def test_an_input_that_stops_is_silence_too(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    await music(core)
    await says_no_more(wled)


async def test_a_paused_ledfx_tells_the_silence_and_then_nothing(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    await music(core)

    core.virtuals.paused = True
    core.events.fire_event(GlobalPauseEvent(True))
    async with meanwhile(music(core, 60)):
        await says_no_more(wled)
    assert wled.heard == []

    core.virtuals.paused = False
    core.events.fire_event(GlobalPauseEvent(False))
    await music(core)
    assert hears_music(wled)


async def test_a_pause_in_the_middle_of_a_song_is_silence_at_once(
    core: MagicMock, wled: WledReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    await switch_on(core)
    # The end of the sound itself would only be noticed much later.
    monkeypatch.setattr("ledfx.sound_watch.SOUND_HOLDS_SECONDS", 60)
    async with meanwhile(music(core, 60)):
        await until(lambda: hears_music(wled))

        core.virtuals.paused = True
        core.events.fire_event(GlobalPauseEvent(True))
        await says_no_more(wled)


async def test_the_silence_is_told_three_times(
    core: MagicMock, wled: WledReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wi-Fi loses packets, and a WLED would go on with the last sound."""
    await switch_on(core)
    # The sound does not end by itself before.
    monkeypatch.setattr("ledfx.sound_watch.SOUND_HOLDS_SECONDS", 60)
    await music(core)
    wled.forget()
    await core.integrations.set_active("sound", False)
    await until(lambda: running(core).status == Status.DISCONNECTED)
    await asyncio.sleep(0.05)
    assert [heard.is_silence() for heard in wled.heard] == [True] * 3


async def test_a_block_that_comes_late_is_not_sent(
    core: MagicMock, wled: WledReceiver
) -> None:
    """The audio thread hands it over, and then LedFx is paused or switched off."""
    await switch_on(core)
    await music(core)
    late = _packet(1, 1, False, bytes(16), 440)
    core.virtuals.paused = True
    wled.forget()
    running(core)._send(late)
    core.virtuals.paused = False
    integration = running(core)
    integration._listen(False)  # what switching it off does first
    integration._send(late)
    await core.integrations.set_active("sound", False)
    await until(lambda: integration.status == Status.DISCONNECTED)
    integration._send(late)
    await asyncio.sleep(0.05)
    assert all(heard.is_silence() for heard in wled.heard)


async def test_each_network_gets_the_sound_once(
    core: MagicMock, networks: list[IPv4Interface]
) -> None:
    """This computer can be on one of them by cable and by Wi-Fi."""
    networks[:] = [
        IPv4Interface("127.0.0.1/24"),
        IPv4Interface("127.0.0.2/24"),
        IPv4Interface("127.0.1.1/24"),
    ]
    await switch_on(core)
    sender = running(core)._sender
    assert sender is not None
    assert [str(each.own_address) for each in sender.destinations] == [
        "127.0.0.2",
        "127.0.1.1",
    ]
    assert {each.to for each in sender.destinations} == {WLED_SOUND_GROUP}


async def test_two_devices_that_are_one_wled_get_the_sound_once(
    core: MagicMock, shelf: StandInWled
) -> None:
    add_wled(core, "shelf-again")
    await switch_on(core, send_to="chosen", device_ids=["shelf", "shelf-again"])
    sender = running(core)._sender
    assert sender is not None
    assert sender.destinations == [_Destination(IPv4Address("127.0.0.1"))]


async def test_the_system_is_not_asked_for_addresses_with_each_packet(
    core: MagicMock, wled: WledReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx hears its own packets, and that would hold up the drawing."""
    monkeypatch.setattr(wled_audio_sync, "LOOK_AGAIN_SECONDS", 60)
    await switch_on(core)
    asked = MagicMock(wraps=psutil.net_if_addrs)
    monkeypatch.setattr(psutil, "net_if_addrs", asked)
    await music(core)
    assert hears_music(wled)
    asked.assert_not_called()


async def test_a_network_that_takes_no_packet_is_told(
    core: MagicMock,
    port: int,
    shelf: StandInWled,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(wled_audio_sync, "REFUSED_PACKETS", 5)
    shelf.set_audio(enabled=True, mode=2, port=port)
    shelf.gets_sound = True
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "ready")

    def no_route(self: _Sender, destination: _Destination, packet: bytes) -> None:
        raise OSError(errno.ENETUNREACH, "Network is unreachable")

    with monkeypatch.context() as cable_out:
        cable_out.setattr(_Sender, "_send_to", no_route)
        await music(core, 0.5)
        await until(lambda: trouble(core) is not None)
    told = trouble(core)
    assert told is not None
    assert (told.code, told.reason) == (
        TroubleCode.LOCAL,
        "This computer can't send to its network.",
    )
    assert running(core).status == Status.CONNECTING
    assert (told_of(core).state, told_of(core).reason) == (
        "not_hearing",
        "This computer can't send to this WLED.",
    )

    await music(core)
    await until(lambda: running(core).status == Status.CONNECTED)
    assert told_of(core).state == "ready"


async def test_a_port_that_is_taken_doesnt_keep_it_from_sending(
    core: MagicMock, wled: WledReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It then can't tell whether others send."""

    def taken(port: int, is_own: Callable[[str, int], bool]) -> None:
        raise OSError(errno.EADDRINUSE, "Address already in use")

    monkeypatch.setattr(wled_audio_sync, "_OtherSenders", taken)
    await switch_on(core)
    assert running(core).status == Status.CONNECTED
    await music(core)
    assert hears_music(wled)


async def test_switching_off_leaves_no_wled_in_the_middle_of_a_song(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    await music(core)
    await core.integrations.set_active("sound", False)
    await until(lambda: running(core).status == Status.DISCONNECTED)
    await says_no_more(wled)


async def test_switched_off_and_on_at_once_it_goes_on(
    core: MagicMock, wled: WledReceiver
) -> None:
    await switch_on(core)
    await music(core)
    await core.integrations.set_active("sound", False)
    await switch_on(core)
    await until(lambda: running(core).status == Status.CONNECTED)
    wled.forget()
    await music(core)
    assert hears_music(wled)


async def test_a_wled_that_is_not_found_is_told_and_the_others_get_the_sound(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = {"127.0.0.1": IPv4Address("127.0.0.1")}

    async def look_up(host: str) -> IPv4Address:
        if host not in known:
            raise OutputNotReady("no such host")
        return known[host]

    monkeypatch.setattr(wled_audio_sync, "look_up", look_up)
    add_wled(core, "desk", "wled-desk.local")
    receiver = WledReceiver(port, address="127.0.0.1")
    try:
        await switch_on(core, send_to="chosen", device_ids=["shelf", "desk"])
        told = trouble(core)
        assert told is not None
        assert (told.code, told.reason) == (
            TroubleCode.UNKNOWN_HOST,
            'LedFx can\'t find "Desk".',
        )
        await until(lambda: told_of(core, "desk").state == "no_answer")
        await music(core)
        assert hears_music(receiver)

        known["wled-desk.local"] = IPv4Address("127.0.0.1")
        await until(lambda: running(core).status == Status.CONNECTED)

        # One that can't be looked up for a while keeps the address it had.
        known.clear()
        await asyncio.sleep(0.2)
        assert running(core).status == Status.CONNECTED
    finally:
        receiver.close()


async def test_it_follows_a_wled_that_gets_another_address(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def look_up(host: str) -> IPv4Address:
        return IPv4Address(host)

    monkeypatch.setattr(wled_audio_sync, "look_up", look_up)
    add_wled(core, "desk", "127.0.0.9")
    await switch_on(core, send_to="chosen", device_ids=["desk"])
    sender = running(core)._sender
    assert sender is not None
    assert sender.destinations == [_Destination(IPv4Address("127.0.0.9"))]

    core.devices.get("desk")._set_config_values(ip_address="127.0.0.1")
    await until(lambda: sender.destinations == [_Destination(IPv4Address("127.0.0.1"))])


async def test_it_tells_what_each_chosen_wled_still_needs(
    core: MagicMock, port: int, shelf: StandInWled
) -> None:
    config = {**running(core).config.as_dict(), "send_to": "chosen"}
    await core.integrations.update("sound", {**config, "device_ids": ["shelf"]})
    assert told_of(core).state == "not_checked"

    told = states_told(core)
    await switch_on(core)
    off = await until_state(core, "off")
    assert off.reason == "AudioReactive is switched off in this WLED."
    assert off.changes == [
        SettingChange("enabled", False, True),
        SettingChange("mode", "off", "receive"),
        SettingChange("port", 11988, port),
    ]

    shelf.set_audio(enabled=True, mode=1, port=port)
    await until(lambda: "not_receiving" in told)
    assert told.count("not_receiving") == 1

    shelf.set_audio(enabled=True, mode=2, port=11988)
    other_port = await until_state(core, "other_port")
    assert other_port.reason == (
        f"This WLED listens on port 11988, and LedFx sends on port {port}."
    )

    shelf.set_audio(enabled=True, mode=2, port=port)
    assert (await until_state(core, "ready")).changes == ()
    assert shelf.written == []


async def test_one_that_gets_no_sound_may_need_a_restart(
    core: MagicMock, port: int, shelf: StandInWled
) -> None:
    shelf.set_audio(enabled=True, mode=2, port=port)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "ready")

    async with meanwhile(music(core, 60)):
        told = await until_state(core, "not_hearing")
        assert "restart" in told.reason
        shelf.gets_sound = True
        await until_state(core, "ready")


async def test_it_says_when_ledfx_itself_lights_the_wled(
    core: MagicMock, port: int, shelf: StandInWled
) -> None:
    shelf.set_audio(enabled=True, mode=2, port=port)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    assert not (await until_state(core, "ready")).lit_by_ledfx

    light = MagicMock(runs=True)
    light.config.preview_only = False
    light.name = "Kitchen"
    core.virtuals.on_device.side_effect = {"shelf": [light]}.get
    lit = told_of(core)
    assert (lit.state, lit.lit_by_ledfx) == ("lit_by_ledfx", True)
    assert lit.reason.startswith('LedFx lights this WLED with "Kitchen"')

    # What is wrong comes first.
    shelf.set_audio(enabled=False, mode=2, port=port)
    assert (await until_state(core, "off")).lit_by_ledfx

    light.config.preview_only = True  # it sends nothing to the WLED
    assert not told_of(core).lit_by_ledfx
    light.config.preview_only = False
    light.runs = False
    assert not told_of(core).lit_by_ledfx


async def test_one_answer_can_get_lost(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelf.set_audio(enabled=True, mode=2, port=port)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "ready")
    await until_it_rests(monkeypatch, running(core)._ask_now)

    shelf.is_there = False
    for state in ("ready", "no_answer"):
        await running(core)._ask(DeviceId("shelf"))
        assert told_of(core).state == state


async def test_a_person_sets_it_up(
    core: MagicMock, port: int, shelf: StandInWled
) -> None:
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")

    shelf.has_pin = True
    locked = await until_state(core, "locked")
    assert "enter the PIN" in locked.reason
    assert len(locked.changes) == 3
    with pytest.raises(LockedWithPin):
        await running(core).set_up_wled(DeviceId("shelf"))

    shelf.has_pin = False
    done = await running(core).set_up_wled(DeviceId("shelf"))
    assert (len(done.changed), done.also_changed) == (3, [])
    await until_state(core, "ready")


async def test_it_says_that_a_wled_restarts_while_it_sets_it_up(
    core: MagicMock, shelf: StandInWled
) -> None:
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    shelf.seconds_away = 3600
    states = states_told(core)
    press = asyncio.create_task(running(core).set_up_wled(DeviceId("shelf")))
    told = await until_state(core, "restarting")
    assert "It can take some minutes" in told.reason
    assert told.changes == ()
    await until(lambda: shelf.restarts == 1)
    shelf._come_back()
    await press
    assert told_of(core).state == "ready"
    await until(
        lambda: [state for state, _ in groupby(states)][-2:] == ["restarting", "ready"]
    )


async def test_a_wled_can_come_back_at_another_address(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_TO_COME_BACK", 15)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    shelf.seconds_away = 3600
    press = asyncio.create_task(running(core).set_up_wled(DeviceId("shelf")))
    await until(lambda: shelf.restarts == 1)
    shelf.address = "127.0.0.9"
    core.devices.get("shelf")._set_config_values(ip_address="127.0.0.9")
    shelf._come_back()
    assert len((await press).changed) == 3
    assert told_of(core).state == "ready"


async def test_each_integration_with_the_wled_is_told_of_its_set_up(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = {"send_to": "chosen", "device_ids": ["shelf"], "port": port}
    for name in ("Other", "Without"):
        chosen = config if name == "Other" else {**config, "device_ids": []}
        core.integrations.add("wled_audio_sync", {**chosen, "name": name})
    other, without = (i for i in core.integrations.values() if i.id != "sound")
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await core.integrations.set_active(other.id, True)
    await until(lambda: other.chosen_wleds()[0].state == "off")
    await until_state(core, "off")
    await until_it_rests(monkeypatch, running(core)._ask_now, other._ask_now)
    said: list[str | None] = []

    def listen(event: ResourceChangedEvent) -> None:
        said.append(event.id)

    core.events.add_listener(listen, Event.RESOURCE_CHANGED)
    press = asyncio.create_task(running(core).set_up_wled(DeviceId("shelf")))
    await until(lambda: set(said) == {"sound", other.id})
    await press
    # Without waiting for its next look.
    await until(lambda: other.chosen_wleds()[0].state == "ready")
    assert without.id not in said


async def test_a_wled_that_comes_back_after_all_is_ready_without_a_second_press(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_TO_COME_BACK", 1)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    shelf.seconds_away = 3600
    with pytest.raises(NotReady, match="Switch the WLED off and on once"):
        await running(core).set_up_wled(DeviceId("shelf"))
    # Not what LedFx knew before the restart, with the set-up offered again.
    assert (told_of(core).state, told_of(core).changes) == ("no_answer", ())
    await until(lambda: not shelf.is_there)

    with pytest.raises(NotReady, match="does not answer"):
        await running(core).set_up_wled(DeviceId("shelf"))
    assert told_of(core).state == "no_answer"

    shelf._come_back()
    await until_state(core, "ready")
    assert (len(shelf.written), shelf.restarts) == (1, 1)


async def test_it_says_beforehand_that_a_wled_can_only_be_set_up_by_hand(
    core: MagicMock, port: int, shelf: StandInWled
) -> None:
    shelf.settings["um"]["Temperature"] = {"names": []}
    shelf._store()
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    told = await until_state(core, "cannot_set_up")
    assert "can't keep Temperature:names as it is" in told.reason
    assert f"the sync port to {port}" in told.reason
    assert (told.changes, shelf.written) == ((), [])


async def test_one_that_has_not_restarted_since_is_not_ready(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It says so without any sound."""
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_TO_RESTART", 0.2)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    shelf.ignores_restart = True
    with pytest.raises(NotReady, match="has not restarted"):
        await running(core).set_up_wled(DeviceId("shelf"))
    told = await until_state(core, "not_hearing")
    assert "Switch it off and on again" in str(told.told)
    shelf._come_back()  # somebody did
    await until_state(core, "ready")


async def test_it_does_not_look_at_a_wled_while_it_sets_it_up(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The WLED is gone meanwhile, and that would be told as trouble."""
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    await until_it_rests(monkeypatch, running(core)._ask_now)
    shelf_id = DeviceId("shelf")
    goes_on = asyncio.Event()

    async def read_slowly(wled: WLED) -> Reading:
        reading = await wled_audio_reactive.read(wled)
        await goes_on.wait()
        return reading

    asked = MagicMock(side_effect=read_slowly)
    monkeypatch.setattr(wled_audio_sync, "read", asked)
    shelf.set_audio(enabled=True, mode=2, port=1)

    # It has begun to look when the person presses.
    look = asyncio.create_task(running(core)._ask(shelf_id))
    await until(lambda: asked.called)
    running(core)._being_set_up.add(shelf_id)
    goes_on.set()
    await look
    finding = running(core)._finding(shelf_id)
    assert finding is not None
    assert finding.state == "off"

    asked.reset_mock()
    await running(core)._ask(shelf_id)
    asked.assert_not_called()


async def test_another_wled_at_its_address_is_left_alone(
    core: MagicMock, port: int, shelf: StandInWled
) -> None:
    device = core.devices.get("shelf")
    device.hardware_id = "112233445566"
    receiver = WledReceiver(port, address="127.0.0.1")
    try:
        await switch_on(core, send_to="chosen", device_ids=["shelf"])
        assert "Another WLED" in (await until_state(core, "no_answer")).reason
        await until(lambda: trouble(core) is not None)
        told = trouble(core)
        assert told is not None
        assert told.reason == 'LedFx can\'t find "Shelf".'
        # With nobody to send to, LedFx lets go of the input: an effect needs it.
        core.audio_service.subscribe(lambda: None)
        await until(AudioInputSource.stream_active)  # a thread opens it
        await music(core)
        assert not hears_music(receiver)

        with pytest.raises(Conflict, match="Another WLED"):
            await running(core).set_up_wled(DeviceId("shelf"))
        assert (shelf.written, shelf.restarts) == ([], 0)

        device.hardware_id = shelf.mac
        await until(lambda: running(core).status == Status.CONNECTED)
        await music(core)
        assert hears_music(receiver)
    finally:
        receiver.close()


async def test_what_the_old_address_answers_is_not_told_of_the_new_one(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The router gave the old address to another WLED."""
    monkeypatch.setattr(wled_audio_sync, "ASK_AGAIN_SECONDS", 60)
    monkeypatch.setattr(wled_audio_sync, "LOOK_AGAIN_SECONDS", 60)
    device = core.devices.get("shelf")
    device.hardware_id = "112233445566"
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    assert "Another WLED" in (await until_state(core, "no_answer")).reason
    states_when_told = states_told(core)

    shelf.address = "127.0.0.9"
    shelf.mac = device.hardware_id
    device.update_config({"ip_address": shelf.address})
    assert told_of(core).state == "not_checked"
    # Without waiting for the next time that it asks.
    await until_state(core, "off")
    await until(lambda: "off" in states_when_told)
    assert states_when_told[0] == "not_checked"
    new = IPv4Address("127.0.0.9")
    await until(lambda: running(core)._address_of(DeviceId("shelf")) == new)


async def test_a_new_address_counts_while_the_old_one_is_asked_for_the_first_time(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    gives_up = asyncio.Event()
    asked: list[str] = []

    async def read_the_old_one_slowly(wled: WLED) -> Reading:
        asked.append(wled.ip_address)
        if wled.ip_address == "127.0.0.1":
            await gives_up.wait()
        return await wled_audio_reactive.read(wled)

    monkeypatch.setattr(wled_audio_sync, "read", read_the_old_one_slowly)
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until(lambda: asked == ["127.0.0.1"])
    await until(lambda: running(core).status == Status.CONNECTED)
    await until_it_rests(monkeypatch, running(core)._look_now)
    told = states_told(core)
    shelf.address = "127.0.0.9"
    core.devices.get("shelf").update_config({"ip_address": shelf.address})
    await until(lambda: told == ["not_checked"])
    gives_up.set()
    await until_state(core, "off")


async def test_an_answer_that_comes_after_the_address_has_changed_is_dropped(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    device = core.devices.get("shelf")

    async def read_slowly(wled: WLED) -> Reading:
        reading = await wled_audio_reactive.read(wled)
        device.hardware_id = "112233445566"
        device._set_config_values(ip_address="127.0.0.9")
        return reading

    await until_it_rests(monkeypatch, running(core)._look_now, running(core)._ask_now)
    monkeypatch.setattr(wled_audio_sync, "read", read_slowly)
    await running(core)._ask(DeviceId("shelf"))
    assert told_of(core).state == "not_checked"


async def test_a_set_up_at_the_old_address_says_nothing_of_the_new_one(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")

    async def set_up_while_it_moves(
        wled: WLED,
        device_id: DeviceId,
        port: int,
        *,
        mac: str | None,
        find_again: Callable[[], Awaitable[WLED]],
    ) -> WledSetUp:
        await find_again()
        core.devices.get("shelf").update_config({"ip_address": "127.0.0.9"})
        return WledSetUp(device_id, [], [])

    monkeypatch.setattr(wled_audio_sync, "set_up", set_up_while_it_moves)
    await running(core).set_up_wled(DeviceId("shelf"))
    assert told_of(core).state == "not_checked"


async def test_the_wled_to_set_up_is_the_one_that_was_there_when_asked(
    core: MagicMock, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when its device is deleted while LedFx looks up its address."""
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    device = core.devices.get("shelf")
    device.hardware_id = "112233445566"

    async def look_up(host: str) -> IPv4Address:
        device.hardware_id = None
        return IPv4Address(host)

    monkeypatch.setattr(wled_audio_sync, "look_up", look_up)
    with pytest.raises(Conflict, match="Another WLED"):
        await running(core).set_up_wled(DeviceId("shelf"))
    assert shelf.written == []


async def test_one_that_is_no_longer_chosen_is_not_left_in_the_middle_of_a_song(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver = WledReceiver(port, address="127.0.0.1")
    try:
        add_wled(core, "desk", "127.0.0.9")
        await switch_on(core, send_to="chosen", device_ids=["shelf", "desk"])
        await until_it_rests(monkeypatch, running(core)._look_now)
        async with meanwhile(music(core, 60)):
            await until(lambda: hears_music(receiver))
            core.integrations.forget_device("shelf")
            await says_no_more(receiver)
    finally:
        receiver.close()


async def test_it_says_when_one_of_two_wleds_can_no_longer_be_reached(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wled_audio_sync, "REFUSED_PACKETS", 5)
    shelf.set_audio(enabled=True, mode=2, port=port)
    shelf.gets_sound = True
    add_wled(core, "desk", "127.0.0.9")
    await switch_on(core, send_to="chosen", device_ids=["shelf", "desk"])
    await until_state(core, "ready")
    await until_it_rests(monkeypatch, running(core)._look_now, running(core)._ask_now)
    said: list[str | None] = []

    def listen(event: ResourceChangedEvent) -> None:
        if event.resource is Resource.INTEGRATION:
            said.append(event.id)

    core.events.add_listener(listen, Event.RESOURCE_CHANGED)
    really_send = _Sender._send_to

    def not_to_the_shelf(
        self: _Sender, destination: _Destination, packet: bytes
    ) -> None:
        if destination.to == IPv4Address("127.0.0.1"):
            raise OSError(errno.EHOSTUNREACH, "No route to host")
        really_send(self, destination, packet)

    with monkeypatch.context() as cable_out:
        cable_out.setattr(_Sender, "_send_to", not_to_the_shelf)
        await music(core, 0.5)
    assert told_of(core).state == "not_hearing"
    assert said == ["sound"]
    await music(core)
    assert told_of(core).state == "ready"
    assert said == ["sound"] * 2


async def test_each_wled_has_its_time_to_say_that_it_hears(
    core: MagicMock, port: int, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not since LedFx told the first of them of the sound."""
    monkeypatch.setattr(wled_audio_sync, "HEARS_WITHIN_SECONDS", 1800)
    monkeypatch.setattr("ledfx.sound_watch.SOUND_HOLDS_SECONDS", 60)
    shelf.set_audio(enabled=True, mode=2, port=port)
    add_wled(core, "desk", "127.0.0.9")
    await switch_on(core, send_to="chosen", device_ids=["desk"])
    sender = running(core)._sender
    assert sender is not None
    told_since = sender.told_sound_since
    desk = _Destination(IPv4Address("127.0.0.9"))
    at_the_shelf = _Destination(IPv4Address("127.0.0.1"))
    async with meanwhile(music(core, 60)):
        await until(lambda: desk in told_since)
        told_since[desk] -= 3600  # an hour ago
        chosen = {"device_ids": ["desk", "shelf"]}
        running(core)._config = running(core).config.model_copy(update=chosen)
        await until(lambda: at_the_shelf in told_since)
        await running(core)._ask(DeviceId("shelf"))
        assert told_of(core).state == "ready"
        told_since[at_the_shelf] -= 3600
        await until_state(core, "not_hearing")


async def test_only_a_chosen_wled_of_one_that_is_on_can_be_set_up(
    core: MagicMock, shelf: StandInWled
) -> None:
    await switch_on(core)
    with pytest.raises(NotFound):
        running(core).check_can_set_up(DeviceId("shelf"))
    await switch_on(core, send_to="chosen", device_ids=["shelf"])
    await until_state(core, "off")
    running(core).check_can_set_up(DeviceId("shelf"))
    running(core)._findings.clear()
    with pytest.raises(Conflict, match="has not looked at this WLED yet"):
        running(core).check_can_set_up(DeviceId("shelf"))
    await core.integrations.set_active("sound", False)
    with pytest.raises(Conflict, match="Switch the integration on first"):
        running(core).check_can_set_up(DeviceId("shelf"))


async def test_a_deleted_wled_leaves_the_list(
    core: MagicMock, shelf: StandInWled
) -> None:
    add_wled(core, "desk")
    await switch_on(core, send_to="chosen", device_ids=["shelf", "desk"])
    assert core.integrations.using_devices(["desk"]) == ["sound"]
    before = running(core)

    core.integrations.forget_device("desk")

    assert running(core) is before  # it goes on
    assert before.config.device_ids == ["shelf"]
    assert core.config.integrations[0].config["device_ids"] == ["shelf"]
    assert core.integrations.using_devices(["desk"]) == []
    assert [wled.device_id for wled in before.chosen_wleds()] == ["shelf"]

    core.integrations.forget_device("shelf")
    await until(lambda: running(core).status == Status.DISCONNECTED)


async def test_a_deleted_wled_changes_nothing_for_one_that_sends_to_all(
    core: MagicMock, shelf: StandInWled
) -> None:
    await switch_on(core, send_to="all", device_ids=["shelf"])
    assert core.integrations.using_devices(["shelf"]) == []

    core.integrations.forget_device("shelf")
    # It is not in the list either, should it send to chosen ones again.
    assert core.config.integrations[0].config["device_ids"] == []


async def test_it_says_when_another_device_sends_on_the_same_port(
    core: MagicMock, port: int
) -> None:
    await switch_on(core)
    other = _Sender(port)
    other.destinations = [_Destination(WLED_SOUND_GROUP, LOOPBACK.ip)]
    try:
        async with asyncio.timeout(15):
            while (told := trouble(core)) is None:
                other.send_sound(SILENCE)
                await asyncio.sleep(0.02)
    finally:
        other.close()
    assert told.code == TroubleCode.IN_USE
    assert told.reason == (
        f"Something else on this computer sends sound to WLEDs on port {port} too, "
        "so the lights jump between the two."
    )
    await until(lambda: running(core).status == Status.CONNECTED)
    assert trouble(core) is None


async def test_a_few_packets_of_another_are_not_told(
    core: MagicMock, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As from a LedFx that is being switched off."""
    monkeypatch.setattr(wled_audio_sync, "OTHER_SENDS_AFTER_SECONDS", 60)
    await switch_on(core)
    other = _Sender(port)
    other.destinations = [_Destination(WLED_SOUND_GROUP, LOOPBACK.ip)]
    try:
        for _ in range(10):
            other.send_sound(SILENCE)
            await asyncio.sleep(0.02)
            assert trouble(core) is None
    finally:
        other.close()


async def test_another_one_in_the_same_ledfx_is_told_by_its_name(
    core: MagicMock, port: int
) -> None:
    config = {"name": "Garden", "port": port}
    garden = core.integrations.add("wled_audio_sync", config)
    await core.integrations.set_active(garden.id, True)
    await switch_on(core)
    async with meanwhile(music(core, 60)):
        await until(lambda: trouble(core) is not None)
        told = trouble(core)
    assert told is not None
    assert told.code == TroubleCode.IN_USE
    assert told.reason.startswith('"Garden" sends sound to WLEDs on port')


def test_its_own_packets_come_from_any_address_of_this_computer(port: int) -> None:
    sender = _Sender(port)
    try:
        sender.own_addresses = frozenset({IPv4Address("192.0.2.5")})
        assert sender.is_from_here("192.0.2.5", sender._own_port)
        assert not sender.is_from_here("192.0.2.6", sender._own_port)
        assert not sender.is_from_here("192.0.2.5", sender._own_port + 1)
    finally:
        sender.close()


async def test_what_ledfx_sends_itself_is_no_other_device(core: MagicMock) -> None:
    await switch_on(core)
    await music(core, seconds=0.6)
    assert running(core).status == Status.CONNECTED


async def test_a_network_that_refuses_a_packet_is_logged_once(
    caplog: pytest.LogCaptureFixture, port: int
) -> None:
    sender = _Sender(port)
    # No interface has this address, so that nothing leaves this computer.
    sender.destinations = [
        _Destination(WLED_SOUND_GROUP, IPv4Address("192.0.2.1")),
        _Destination(IPv4Address("127.0.0.1")),
    ]
    wled = WledReceiver(port, address="127.0.0.1")
    try:
        sender.send_sound(SILENCE)
        sender.send_sound(SILENCE)
        await until(lambda: len(wled.heard) == 2)
    finally:
        sender.close()
        wled.close()
    assert caplog.text.count("Could not send the sound to 239.0.0.1") == 1
