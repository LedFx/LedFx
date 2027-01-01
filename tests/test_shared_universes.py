"""Several Art-Net or sACN devices in one universe."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from unittest.mock import patch

import numpy as np
import pytest
from ledfx_senders.artnet import ArtNetLayout

from ledfx.devices import native_packet, shared_universes
from ledfx.devices.artnet import ArtNetDevice, ArtNetOutput
from ledfx.devices.e131 import E131Device, SharedE131Output
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import OpenAttempt
from ledfx.devices.shared_universes import SharedOutput
from ledfx.devices.universes import UniverseUse, why_not_beside
from tests.e131_helpers import decode_packet
from tests.native_sender_helpers import (
    CaptureArtNet,
    CaptureDevice,
    CaptureE131,
    open_device,
)
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import reason_offline, settle
from tests.test_utilities.waiting import until

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
DARK = (0, 0, 0)


@pytest.fixture
def no_waiting_frame_goes_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the devices' own frames send."""
    monkeypatch.setattr(shared_universes, "SENT_AFTER_S", 60.0)


def show(device: CaptureDevice, color: tuple[int, int, int]) -> None:
    device.flush(np.full((device.pixel_count, 3), color, dtype=np.float64))


def pictures(device: CaptureArtNet) -> list[bytes]:
    """The channels of each packet of the newest sender that device opened."""
    return [packet[18:] for packet, _ in device.built[-1]._engine.captures()]


@asynccontextmanager
async def art_net(
    *first_channels: int, **settings: object
) -> AsyncGenerator[list[CaptureArtNet], None]:
    """Devices of one LED each, opened in this order."""
    context = device_context()
    devices = [
        await open_device(
            CaptureArtNet,
            context,
            1,
            **{"name": f"Light {first}", "dmx_start_address": first, **settings},
        )
        for first in first_channels
    ]
    try:
        yield devices
    finally:
        for device in devices:
            await device.async_shutdown()


def bring_into_step(*devices: CaptureDevice) -> None:
    for _ in range(shared_universes.KEEPS_UP_AFTER_ROUNDS + 1):
        for device in devices:
            show(device, DARK)


async def test_a_device_alone_sends_each_frame_at_once() -> None:
    async with art_net(1) as [device]:
        for count, color in enumerate((RED, GREEN, BLUE), start=1):
            show(device, color)
            assert len(pictures(device)) == count
            assert tuple(pictures(device)[-1][:3]) == color


@pytest.mark.usefixtures("no_waiting_frame_goes_out")
async def test_two_lights_of_a_universe_go_out_in_one_packet() -> None:
    async with art_net(1, 4) as [one, other]:
        assert len(one.built) == 1 and other.built == []
        bring_into_step(one, other)
        before = len(pictures(one))
        for _ in range(3):
            show(one, RED)
            show(other, GREEN)
        sent = pictures(one)[before:]
        assert [tuple(picture[:6]) for picture in sent] == [RED + GREEN] * 3


@pytest.mark.usefixtures("no_waiting_frame_goes_out")
async def test_no_frame_is_lost_while_nobody_keeps_up_yet() -> None:
    async with art_net(1, 4) as [one, other]:
        show(one, RED)
        show(other, GREEN)
        assert pictures(one) == []
        show(one, BLUE)
        assert [tuple(picture[:6]) for picture in pictures(one)] == [RED + GREEN]


@pytest.mark.usefixtures("no_waiting_frame_goes_out")
async def test_a_light_that_stops_holds_the_other_up_for_one_frame() -> None:
    async with art_net(1, 4) as [one, other]:
        bring_into_step(one, other)
        before = len(pictures(one))
        show(one, RED)
        assert len(pictures(one)) == before
        show(one, GREEN)
        # The first frame, and then the second, without a wait.
        sent = pictures(one)[before:]
        assert [tuple(picture[:3]) for picture in sent] == [RED, GREEN]
        show(one, BLUE)
        assert tuple(pictures(one)[-1][:3]) == BLUE


async def test_a_frame_that_no_other_follows_goes_out_too() -> None:
    async with art_net(1, 4) as [one, other]:
        show(other, BLUE)
        await until(lambda: pictures(one))
        assert tuple(pictures(one)[-1][:6]) == DARK + BLUE


async def test_a_device_that_leaves_takes_only_its_own_light_along() -> None:
    async with art_net(1, 4) as [one, other]:
        show(one, RED)
        show(other, GREEN)
        show(one, RED)
        one.deactivate()
        await settle(one)
        assert not one.built[0].closed
        assert tuple(pictures(one)[-1][:6]) == DARK + GREEN
        # Alone again.
        show(other, BLUE)
        assert tuple(pictures(one)[-1][:6]) == DARK + BLUE
        other.deactivate()
        await settle(other)
        assert one.built[0].closed
        assert tuple(pictures(one)[-1][:6]) == DARK + DARK


async def test_a_device_between_two_others_brings_them_together() -> None:
    context = device_context()
    first = await open_device(CaptureArtNet, context, 1, name="First", universe=0)
    last = await open_device(
        CaptureArtNet, context, 1, name="Last", universe=1, dmx_start_address=100
    )
    show(first, RED)
    show(last, GREEN)
    assert not first.built[0].closed and not last.built[0].closed
    # Two LEDs at the end of universe 0, and two at the beginning of universe 1.
    between = await open_device(
        CaptureArtNet, context, 4, name="Between", dmx_start_address=505
    )
    try:
        assert between.built == []
        kept, ended = first.built[0], last.built[0]
        if kept.closed:
            kept, ended = ended, kept
        await until(lambda: ended.closed)
        assert not kept.closed
        # The old sender ends without turning its light dark, and the other one shows
        # the light's last color already.
        final_packet, _ = ended._engine.captures()[-1]
        assert any(final_packet[18:])
        shown = {packet[14]: packet[18:] for packet, _ in kept._engine.captures()[-2:]}
        assert tuple(shown[0][:3]) == RED
        assert tuple(shown[1][99:102]) == GREEN
    finally:
        for device in (first, last, between):
            await device.async_shutdown()


@pytest.mark.usefixtures("no_waiting_frame_goes_out")
async def test_the_sender_that_goes_on_has_the_last_word() -> None:
    # The one that ends can still have an old picture under way.
    context = device_context()
    first = await open_device(CaptureArtNet, context, 1, name="First", universe=0)
    last = await open_device(
        CaptureArtNet, context, 1, name="Last", universe=1, dmx_start_address=100
    )
    show(first, RED)
    show(last, GREEN)
    senders = [*first.built, *last.built]
    may_end = asyncio.Event()

    async def take_a_while(output: ArtNetOutput) -> None:
        await may_end.wait()

    with patch.object(ArtNetOutput, "stop", take_a_while):
        between = await open_device(
            CaptureArtNet, context, 4, name="Between", dmx_start_address=505
        )
        sent = {sender: len(sender._engine.captures()) for sender in senders}
        may_end.set()
        await until(lambda: any(sender.closed for sender in senders))
    try:
        [goes_on] = [sender for sender in senders if not sender.closed]
        after = [packet for packet, _ in goes_on._engine.captures()[sent[goes_on] :]]
        shown = {packet[14]: packet[18:] for packet in after}
        assert tuple(shown[0][:3]) == RED
        assert tuple(shown[1][99:102]) == GREEN
    finally:
        for device in (first, last, between):
            await device.async_shutdown()


ART_DMX, ART_SYNC = 0x5000, 0x5200


def codes(device: CaptureArtNet) -> list[int]:
    """The kinds of the packets that the newest sender of device sent."""
    packets = [packet for packet, _ in device.built[-1]._engine.captures()]
    return [int.from_bytes(packet[8:10], "little") for packet in packets]


@asynccontextmanager
async def one_of_two_with_art_sync() -> AsyncGenerator[
    tuple[CaptureArtNet, CaptureArtNet], None
]:
    """Two lights of a universe, both lit. Only the second one wants ArtSync."""
    context = device_context()
    without = await open_device(CaptureArtNet, context, 1, name="Without")
    show(without, RED)
    assert codes(without) == [ART_DMX]
    wants_it = await open_device(
        CaptureArtNet, context, 1, name="Wants it", dmx_start_address=4, sync=True
    )
    try:
        yield without, wants_it
    finally:
        for device in (without, wants_it):
            await device.async_shutdown()


async def test_one_device_with_art_sync_has_it_for_all_that_share_its_universe() -> (
    None
):
    async with one_of_two_with_art_sync() as (without, wants_it):
        [old] = without.built
        await until(lambda: old.closed)
        # The light keeps its color, and all goes out through the new sender.
        assert codes(wants_it)[:2] == [ART_DMX, ART_SYNC]
        assert tuple(pictures(wants_it)[0][:6]) == RED + DARK


async def test_art_sync_ends_when_it_is_switched_off() -> None:
    async with one_of_two_with_art_sync() as (without, wants_it):
        [with_sync] = wants_it.built
        wants_it.update_config({"sync": False})
        await settle(wants_it)
        await until(lambda: with_sync.closed)
        show(without, RED)
        show(wants_it, GREEN)
        show(without, RED)
        assert without.online and wants_it.online
        assert set(codes(wants_it)) == {ART_DMX}
        # The other light was never dark.
        assert {tuple(picture[:3]) for picture in pictures(wants_it)} == {RED}


async def test_art_sync_ends_when_the_device_that_wants_it_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shared_universes, "LEFT_FOR_GOOD_AFTER_S", 0.01)
    async with one_of_two_with_art_sync() as (without, wants_it):
        [with_sync] = wants_it.built
        await wants_it.async_shutdown()
        await until(lambda: with_sync.closed)
        show(without, RED)
        assert len(without.built) == 2 and without.online
        assert set(codes(without)) == {ART_DMX}
        assert {tuple(picture[:6]) for picture in pictures(without)} == {RED + DARK}
        # Nor did the sender with ArtSync turn it dark as it ended.
        final_pictures = [
            packet[18:21]
            for packet, _ in with_sync._engine.captures()
            if packet[8:10] == ART_DMX.to_bytes(2, "little")
        ]
        assert {tuple(picture) for picture in final_pictures} == {RED}


async def test_a_device_with_art_sync_that_is_changed_keeps_its_sender() -> None:
    async with one_of_two_with_art_sync() as (without, wants_it):
        [with_sync] = wants_it.built
        wants_it.update_config({"rgb_order": "GRB"})
        await settle(wants_it)
        show(without, RED)
        show(wants_it, GREEN)
        assert wants_it.built == [with_sync] and not with_sync.closed


async def test_a_light_can_get_another_universe_size_than_its_neighbor() -> None:
    async with art_net(1, 510 - 3) as [one, other]:
        bring_into_step(one, other)
        show(one, RED)
        show(other, GREEN)
        before = len(pictures(one))
        other.update_config({"packet_size": 512, "dmx_start_address": 510})
        await settle(other)
        assert one.online and other.online
        for _ in range(2):
            show(one, RED)
            show(other, BLUE)
        sent = pictures(one)[before:]
        assert {tuple(picture[:3]) for picture in sent} == {RED}
        assert tuple(sent[-1][509:]) == BLUE


def priorities(device: CaptureE131) -> list[int]:
    """The priority of each data packet of the newest sender that device opened."""
    sent = [packet for packet, _ in device.built[-1]._engine.captures()]
    return [packet[108] for packet in sent if decode_packet(packet)["kind"] == "data"]


async def test_the_highest_priority_counts_for_all_that_share_a_universe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shared_universes, "LEFT_FOR_GOOD_AFTER_S", 0.01)
    context = device_context()
    low, middle, high = devices = [
        await open_device(
            CaptureE131,
            context,
            1,
            name=str(priority),
            channel_offset=3 * i,
            packet_priority=priority,
        )
        for i, priority in enumerate((90, 120, 150))
    ]

    def show_all() -> None:
        for _ in range(2):
            for device in devices:
                if device.is_active():
                    show(device, RED)

    try:
        show_all()
        assert set(priorities(high)) == {150}
        await until(lambda: low.built[0].closed and middle.built[0].closed)
        # The next highest, not that of the light which is there the longest.
        [with_150] = high.built
        await high.async_shutdown()
        await until(lambda: with_150.closed)
        show_all()
        assert set(priorities(low)) == {120}
        assert low.online and middle.online
        # One that a light gets while it is on.
        low.update_config({"packet_priority": 200})
        await settle(low)
        show_all()
        assert set(priorities(low)) == {200}
        assert low.online and middle.online
    finally:
        for device in devices:
            await device.async_shutdown()


@pytest.mark.parametrize("priority", [90, 100])
async def test_devices_that_no_longer_meet_have_their_own_priority_again(
    monkeypatch: pytest.MonkeyPatch, priority: int
) -> None:
    monkeypatch.setattr(shared_universes, "LEFT_FOR_GOOD_AFTER_S", 0.01)
    context = device_context()
    low = await open_device(
        CaptureE131, context, 1, name="Low", packet_priority=priority
    )
    high = await open_device(
        CaptureE131, context, 1, name="High", universe=2, channel_offset=100
    )
    # From the end of universe 1 to the beginning of universe 2.
    between = await open_device(
        CaptureE131, context, 4, name="Between", channel_offset=504
    )
    devices = [low, high, between]
    try:
        await until(lambda: low.built[0].closed or high.built[0].closed)
        for _ in range(2):
            for device in devices:
                show(device, RED)
        await between.async_shutdown()
        await until(lambda: not low.built[-1].closed and not high.built[-1].closed)
        # Never dark, not even before their next frames.
        for device in (low, high):
            sent = [decode_packet(p) for p, _ in device.built[-1]._engine.captures()]
            pictures_sent = [p["payload"] for p in sent if p["kind"] == "data"]
            assert pictures_sent
            for levels in pictures_sent:
                assert isinstance(levels, bytes) and bytes(RED) in levels
        assert set(priorities(low)) == {priority}
        # What comes to one of them later doesn't concern the other.
        later = await open_device(
            CaptureE131,
            context,
            1,
            name="Later",
            channel_offset=3,
            packet_priority=150,
        )
        devices.append(later)
        show(high, RED)
        assert not high.built[-1].closed
        assert set(priorities(high)) == {100}
        assert low.online and high.online and later.online
    finally:
        for device in devices:
            await device.async_shutdown()


async def test_a_sender_that_can_not_be_opened_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shared_universes, "LEFT_FOR_GOOD_AFTER_S", 0.01)
    context = device_context()
    low = await open_device(CaptureE131, context, 1, name="Low", packet_priority=90)
    high = await open_device(CaptureE131, context, 1, name="High", channel_offset=3)
    open_sender = low._open_sender
    failures = [OSError(101, "Network is unreachable")] * 2

    def fail_at_first(
        destination: IPv4Address | None, priority: int
    ) -> SharedE131Output:
        if failures:
            raise failures.pop()
        return open_sender(destination, priority)

    monkeypatch.setattr(low, "_open_sender", fail_at_first)
    try:
        await high.async_shutdown()
        await until(lambda: len(low.built) == 2)
        show(low, RED)
        assert set(priorities(low)) == {90}
        assert not failures and low.online
    finally:
        for device in (low, high):
            await device.async_shutdown()


async def test_a_device_whose_channels_are_taken_waits_for_them() -> None:
    async with art_net(1, 2) as [one, other]:
        assert one.online and not other.online
        assert reason_offline(other)
        one.deactivate()
        await settle(one)
        await until(lambda: other.online)
        show(other, RED)
        assert tuple(pictures(other)[-1][1:4]) == RED


async def test_people_read_the_name_of_who_has_the_channels_without_its_id() -> None:
    async with art_net(1, 2) as [one, other]:
        assert one.log_name != one.name
        assert one.name in reason_offline(other)
        assert one.log_name not in reason_offline(other)


async def test_a_light_that_is_changed_keeps_its_channels() -> None:
    async with art_net(1, 2) as [one, other]:
        assert one.online and not other.online
        open_again = one._connect_to

        async def open_after_a_while(
            destination: IPv4Address, attempt: OpenAttempt
        ) -> ConnectionlessOutput[SharedOutput[ArtNetLayout]]:
            # The other one tries again now and then, whoever leaves.
            other._supervisor.retry_now()
            await asyncio.sleep(0.1)
            return await open_again(destination, attempt)

        with patch.object(one, "_connect_to", open_after_a_while):
            one.update_config({"rgb_order": "GRB"})
            await settle(one)
        assert one.online and not other.online


async def test_a_light_that_goes_off_and_on_does_not_keep_channels_of_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shared_universes, "LEFT_FOR_GOOD_AFTER_S", 0.2)
    async with art_net(1, 2, 9) as [one, other, blinks]:
        one.deactivate()
        await settle(one)
        for _ in range(50):
            blinks.deactivate()
            await settle(blinks)
            blinks.activate()
            await asyncio.sleep(0.05)
            if other.online:
                break
        assert other.online


async def test_a_light_that_comes_while_the_last_one_leaves_stays_lit() -> None:
    async with art_net(1, 4) as [one, other]:
        other.deactivate()
        await settle(other)
        begins, may_end = asyncio.Event(), asyncio.Event()

        async def take_a_while(output: ArtNetOutput) -> None:
            begins.set()
            await may_end.wait()

        with patch.object(ArtNetOutput, "stop", take_a_while):
            one.deactivate()
            await begins.wait()
            other.activate()
            await settle(other)
            show(other, GREEN)
            before = len(pictures(other))
            may_end.set()
            await settle(one)
        # Sent after the last picture of the other sender, which is dark.
        after = pictures(other)[before:]
        assert [tuple(picture[3:6]) for picture in after] == [GREEN]


async def test_an_error_does_not_end_the_wait_for_frames() -> None:
    context = device_context()
    one = await open_device(CaptureE131, context, 1, name="One")
    other = await open_device(CaptureE131, context, 1, name="Other", channel_offset=3)
    try:
        refused = OSError(22, "Invalid argument")
        with patch.object(one.built[0], "send", side_effect=refused) as send:
            show(one, RED)
            await until(lambda: send.called)
            show(one, RED)
            assert not one.online
        with patch.object(one.built[0], "send") as send:
            show(other, GREEN)
            await until(lambda: send.called)
    finally:
        for device in (one, other):
            await device.async_shutdown()


async def test_every_light_of_a_sender_that_fails_is_offline() -> None:
    async with art_net(1, 4) as [one, other]:
        gone = OSError(113, "No route to host")
        with patch.object(one.built[0], "send", side_effect=gone):
            for device in (one, other, one, other):
                show(device, RED)
            assert not one.online and not other.online


async def test_lights_open_a_new_sender_when_one_of_them_gives_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(native_packet, "FAILING_BEFORE_LOST_S", 0.0)
    async with art_net(1, 4) as [one, other]:
        [old] = one.built
        gone = OSError(113, "No route to host")
        with patch.object(old, "send", side_effect=gone):

            def both_have_left() -> bool:
                show(one, RED)
                show(other, GREEN)
                return old.closed

            await until(both_have_left)
        monkeypatch.undo()

        def both_shine() -> bool:
            show(one, RED)
            show(other, GREEN)
            [new] = [*one.built, *other.built][1:] or [old]
            packets = new._engine.captures()
            return bool(packets) and tuple(packets[-1][0][18:24]) == RED + GREEN

        await until(both_shine)


async def test_a_sender_that_was_given_up_repeats_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A light that is only shown in the page keeps its device open and draws nothing.
    # So it never hears that the sender was given up.
    monkeypatch.setattr(native_packet, "FAILING_BEFORE_LOST_S", 0.0)
    context = device_context()
    draws = await open_device(CaptureE131, context, 1, name="Draws")
    silent = await open_device(CaptureE131, context, 1, name="Silent", channel_offset=3)
    try:
        [old] = draws.built
        with patch.object(old, "send", side_effect=OSError(113, "No route to host")):

            def has_a_new_sender() -> bool:
                show(draws, RED)
                return len(draws.built) == 2

            await until(has_a_new_sender)
        with (
            patch.object(old, "service") as old_service,
            patch.object(draws.built[1], "service") as new_service,
        ):
            await until(lambda: new_service.call_count >= 2)
        old_service.assert_not_called()
    finally:
        for device in (draws, silent):
            await device.async_shutdown()


@pytest.mark.parametrize("change", [{"universe": 1}, {"port": 6455}])
async def test_devices_that_meet_nowhere_have_senders_of_their_own(
    change: dict[str, object],
) -> None:
    context = device_context()
    one = await open_device(CaptureArtNet, context, 1, name="One")
    other = await open_device(CaptureArtNet, context, 1, **{"name": "Other", **change})
    assert len(one.built) == len(other.built) == 1
    for device in (one, other):
        await device.async_shutdown()


async def test_sacn_devices_of_a_universe_are_one_source() -> None:
    context = device_context()
    one = await open_device(CaptureE131, context, 1, name="One")
    other = await open_device(CaptureE131, context, 1, name="Other", channel_offset=3)
    for _ in range(2):
        show(one, RED)
        show(other, GREEN)
    assert other.built == []
    [sender] = one.built
    sent = [decode_packet(packet) for packet, _ in sender._engine.captures()]
    [picture] = [packet for packet in sent if packet["kind"] == "data"]
    payload = picture["payload"]
    assert isinstance(payload, bytes)
    assert tuple(payload[:6]) == RED + GREEN
    for device in (one, other):
        await device.async_shutdown()
    assert sender.closed


def art_net_use(**settings: object) -> UniverseUse:
    config = {"name": "New", "ip_address": "127.0.0.1", "pixel_count": 1, **settings}
    return ArtNetDevice.Config.model_validate(config).universe_use()


def sacn_use(**settings: object) -> UniverseUse:
    config = {"name": "New", "transmission": "multicast", "pixel_count": 1, **settings}
    return E131Device.Config.model_validate(config).universe_use()


@pytest.mark.parametrize(
    ("use", "new", "old", "told"),
    [
        (
            art_net_use,
            {"dmx_start_address": 2},
            {},
            {"first": 1, "last": 3},
        ),
        (
            art_net_use,
            {"universe": 1},
            {"pixel_count": 171},
            {"first": 1, "last": 3, "universe": 1},
        ),
        (
            sacn_use,
            {"channel_offset": 2},
            {},
            {"first": 1, "last": 3},
        ),
        # The old one goes on in the next universe after 510 channels.
        (
            art_net_use,
            {"universe": 1, "packet_size": 512},
            {"pixel_count": 171},
            {"first": 1, "last": 3, "universe": 1},
        ),
    ],
)
def test_a_clash_names_the_other_device_and_what_it_has(
    use: Callable[..., UniverseUse],
    new: dict[str, object],
    old: dict[str, object],
    told: dict[str, object],
) -> None:
    clash = why_not_beside(use(**new), use(**old), "Old")
    assert clash is not None
    assert dict(clash.values) == {"name": "Old", **told}


@pytest.mark.parametrize(
    ("use", "new", "old"),
    [
        (art_net_use, {"dmx_start_address": 4}, {}),
        (art_net_use, {"universe": 1}, {}),
        (art_net_use, {"dmx_start_address": 4, "packet_size": 512}, {}),
        (art_net_use, {"dmx_start_address": 4, "even_packet_size": False}, {}),
        # With 512 channels, the old one ends in the first universe.
        (art_net_use, {"universe": 1}, {"pixel_count": 170, "packet_size": 512}),
        (
            sacn_use,
            {"universe": 2, "channel_offset": 390, "universe_size": 512},
            {"pixel_count": 300},
        ),
        (sacn_use, {"channel_offset": 3, "packet_priority": 120}, {}),
    ],
)
def test_other_channels_do_not_clash(
    use: Callable[..., UniverseUse], new: dict[str, object], old: dict[str, object]
) -> None:
    assert why_not_beside(use(**new), use(**old), "Old") is None
    assert why_not_beside(use(**old), use(**new), "New") is None
