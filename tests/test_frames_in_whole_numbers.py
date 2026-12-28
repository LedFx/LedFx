"""A device that takes whole numbers sends a frame of them as it sends the same frame
with fractions, and changes nothing in it."""

from collections.abc import Callable, Iterator
from ipaddress import IPv4Address

import numpy as np
import pytest
from ledfx_senders import ArtNetSender, DDPSender, E131Sender, UDPRealtimeSender
from ledfx_senders.e131 import ChannelLayout, E131Destinations
from numpy.typing import NDArray

from ledfx.configuration.fields import DeviceId
from ledfx.configuration.models import Segment
from ledfx.devices import Device
from ledfx.devices.artnet import WHITE_FUNCS_MAPPING, ArtNetDevice
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.osc import OSCServerDevice
from ledfx.devices.udp import SUPPORTED_PACKETS, UDPRealtimeDevice
from ledfx.devices.wled import WLEDDevice
from tests.test_utilities.drawn_room import STRIP, DrawnRoom, drawn_room

HERE = IPv4Address("127.0.0.1")
PIXELS = 200

Send = Callable[[NDArray[np.number]], None]
Packets = Callable[[], list[bytes]]


def ddp() -> tuple[Send, Packets]:
    sender = DDPSender._test_sender(PIXELS * 3, destination=HERE, mode="capture")
    return sender.send, lambda: [packet for packet, _ in sender._engine.captures()]


def art_net(white_mode: str) -> tuple[Send, Packets]:
    sender = ArtNetSender._test_sender(
        destination=HERE,
        port=6454,
        universe=0,
        packet_size=510,
        even_packet_size=True,
        dmx_start_address=1,
        pixel_count=PIXELS,
        pixels_per_device=0,
        pre_amble=b"",
        post_amble=b"",
        rgb_order="GRB",
        white_mode=white_mode,
        broadcast=False,
        mode="capture",
    )
    return sender.send, lambda: [packet for packet, _ in sender._engine.captures()]


def udp_realtime(packet_type: str) -> tuple[Send, Packets]:
    sender = UDPRealtimeSender._test_sender(
        destination=HERE,
        pixel_count=PIXELS,
        packet_type=packet_type,
        timeout=1,
        minimise_traffic=True,
        keepalive_interval=1000,
        mode="capture",
    )
    return (
        lambda frame: sender.send(frame, 0),
        lambda: [packet for packet, _ in sender._engine.captures()],
    )


def e131() -> tuple[Send, Packets]:
    sender = E131Sender._test_sender(
        ChannelLayout(PIXELS * 3),
        E131Destinations.unicast(HERE),
        mode="capture",
        source_name="LedFx",
    )
    # Each sender has an identifier of its own before the colors.
    return sender.send, lambda: [p[126:] for p, _ in sender._engine.captures()]


SENDERS = {
    "DDP": ddp,
    "E1.31": e131,
    **{f"Art-Net, white {m}": lambda m=m: art_net(m) for m in WHITE_FUNCS_MAPPING},
    **{f"UDP, {t}": lambda t=t: udp_realtime(t) for t in SUPPORTED_PACKETS},
}


def read_only(frame: NDArray[np.float64]) -> NDArray[np.uint8]:
    whole = frame.astype(np.uint8)
    whole.flags.writeable = False
    return whole


@pytest.mark.parametrize("name", SENDERS)
def test_the_same_packets(name: str) -> None:
    """Also when one light gives way to another, and the frames change their kind."""
    chance = np.random.default_rng(3754)
    first, second = chance.integers(0, 256, (2, PIXELS, 3)).astype(np.float64)
    frames = [first, first, second, first, first, second]
    in_fractions, sent_in_fractions = SENDERS[name]()
    in_whole_numbers, sent_in_whole_numbers = SENDERS[name]()
    in_turns, sent_in_turns = SENDERS[name]()

    for number, frame in enumerate(frames):
        whole = read_only(frame)
        in_fractions(frame)
        in_whole_numbers(whole)
        in_turns(whole if number % 2 else frame)
        np.testing.assert_array_equal(whole, frame)

    assert sent_in_fractions()
    assert sent_in_whole_numbers() == sent_in_fractions()
    assert sent_in_turns() == sent_in_fractions()


@pytest.mark.parametrize(
    "device", [ArtNetDevice, DDPDevice, E131Device, UDPRealtimeDevice, WLEDDevice]
)
def test_devices_that_send_whole_numbers_take_them(device: type[Device]) -> None:
    assert device.TAKES_WHOLE_NUMBERS


def test_osc_sends_fractions() -> None:
    assert not OSCServerDevice.TAKES_WHOLE_NUMBERS


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch) -> Iterator[DrawnRoom]:
    for room in drawn_room(monkeypatch, pixels=PIXELS):
        room.draw(0.1)
        room.take_frames()
        yield room


def finished(level: int) -> NDArray[np.uint8]:
    return read_only(np.full((PIXELS, 3), level, dtype=np.float64))


def test_the_only_lights_finished_frame_is_kept_as_it_came(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")
    frame = finished(7)

    lamp.update_pixels(STRIP, [(frame, 0, PIXELS - 1)])

    assert lamp._pixels is frame
    np.testing.assert_array_equal(room.take_frames()[-1], frame)


def test_nobody_writes_into_a_finished_frame(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")
    frame = finished(7)
    lamp.update_pixels(STRIP, [(frame, 0, PIXELS - 1)])

    lamp.update_pixels(STRIP, [(np.full((10, 3), 9.5), 0, 9)])

    shown = lamp.shown_frame()
    assert (shown[:10] == 9.5).all() and (shown[10:] == 7).all()
    assert (frame == 7).all()

    lamp.update_pixels(STRIP, [(frame, 0, PIXELS - 1)])
    lamp.turn_pixels_black_of(STRIP)

    assert not lamp.shown_frame().any()
    assert (frame == 7).all()


def test_a_pause_after_a_finished_frame_is_black(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")
    frame = finished(7)
    lamp.update_pixels(STRIP, [(frame, 0, PIXELS - 1)])
    room.take_frames()

    lamp.send_black()

    assert not room.take_frames()[-1].any()
    assert (frame == 7).all()


def test_pixels_that_no_light_has_any_more_turn_black_after_a_finished_frame(
    room: DrawnRoom,
) -> None:
    room.core.config.flush_on_deactivate = True
    lamp = room.core.devices.get("lamp")
    frame = finished(7)
    lamp.update_pixels(STRIP, [(frame, 0, PIXELS - 1)])
    lamp.clear_virtual_segments(STRIP)
    lamp.add_segments_batch(STRIP, [(0, 99)])

    lamp.turn_unused_pixels_black()

    shown = lamp.shown_frame()
    assert (shown[:100] == 7).all() and not shown[100:].any()
    assert (frame == 7).all()


def test_a_light_on_a_part_of_the_device_writes_there(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")

    lamp.update_pixels(STRIP, [(finished(7)[:50], 100, 149)])

    shown = lamp.shown_frame()
    assert shown.shape == (PIXELS, 3)
    assert (shown[100:150] == 7).all() and (shown[:100, 0] == 255).all()


def test_previews_get_fractions_of_a_finished_frame_too(room: DrawnRoom) -> None:
    """They get one kind of frame from every light."""
    lamp = room.core.devices.get("lamp")

    sent = lamp.update_pixels(
        STRIP, [(finished(7), 0, PIXELS - 1)], copy_sent_frame=True
    )

    assert sent is not None and sent.dtype == np.float64
    assert lamp.shown_frame().dtype == np.float64


def test_a_frame_that_may_change_is_copied(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")
    frame = finished(7).copy()
    lamp.update_pixels(STRIP, [(frame, 0, PIXELS - 1)])

    frame[:] = 200

    assert (lamp.shown_frame() == 7).all()


def test_a_light_that_shares_the_device_writes_its_part(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")
    room.core.virtuals.set_segments(STRIP, [Segment(DeviceId("lamp"), 0, 99, False)])
    room.add_light("other", ["lamp", 100, PIXELS - 1, False])
    room.draw(0.1)
    lamp.update_pixels("other", [(finished(9)[100:], 100, PIXELS - 1)])

    lamp.update_pixels(STRIP, [(finished(7)[:100], 0, 99)])

    shown = lamp.shown_frame()
    assert (shown[:100] == 7).all() and (shown[100:] == 9).all()


def test_a_frame_that_comes_after_the_end_is_dropped(room: DrawnRoom) -> None:
    lamp = room.core.devices.get("lamp")
    lamp.deactivate()

    lamp.update_pixels(STRIP, [(finished(7), 0, PIXELS - 1)])

    assert lamp._pixels is None
