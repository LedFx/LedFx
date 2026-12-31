"""A device whose sends can wait sends from a thread of its own (FrameSender):
the thread that draws hands each frame over and goes on, the sender sends the
newest frame, and the black frame goes out before the output closes."""

import logging
import threading
import time
from typing import Annotated
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import Device, Preparation
from ledfx.devices.context import DeviceContext
from ledfx.devices.frame_sender import WaitingFrame
from ledfx.devices.output_supervisor import OpenAttempt, OutputLost
from ledfx.utils import BaseRegistry, RegistryLoader
from tests.test_utilities.device_context import RecordingEvents, device_context
from tests.test_utilities.device_output import flush_and_wait, settle
from tests.test_utilities.logged import logged

# Seconds a test waits for a thread before it fails; one that works waits less.
WAIT_S = 10.0


class SlowOutput:
    """An output whose sends wait while it is held, and that keeps the
    first number of each frame it sends, and when it closes."""

    def __init__(self) -> None:
        self.happened: list[str] = []
        self.sent_on: list[str] = []
        self._changed = threading.Condition()
        self._released = threading.Event()
        self._released.set()
        # Raised by the next send, when set.
        self.failure: Exception | None = None

    def hold(self) -> None:
        """Sends wait from now on, until release."""
        self._released.clear()

    def release(self) -> None:
        self._released.set()

    def send(self, frame: NDArray[np.generic]) -> None:
        with self._changed:
            self.happened.append(f"sending {frame[0][0]:g}")
            self._changed.notify_all()
        self._released.wait(WAIT_S)
        if self.failure is not None:
            failure, self.failure = self.failure, None
            raise failure
        with self._changed:
            self.happened.append(f"sent {frame[0][0]:g}")
            self.sent_on.append(threading.current_thread().name)
            self._changed.notify_all()

    def close(self) -> None:
        with self._changed:
            self.happened.append("closed")
            self._changed.notify_all()

    def wait_for(self, what: str) -> None:
        with self._changed:
            assert self._changed.wait_for(lambda: what in self.happened, WAIT_S), (
                f"never {what}: {self.happened}"
            )

    def wait_until_sent(self, count: int) -> None:
        with self._changed:
            assert self._changed.wait_for(lambda: len(self.sent()) >= count, WAIT_S), (
                f"never sent {count}: {self.happened}"
            )

    def sent(self) -> list[str]:
        return [step for step in self.happened if step.startswith("sent ")]


@BaseRegistry.no_registration
class SerialStrip(Device[SlowOutput]):
    """A strip whose sends can wait, as on a serial line."""

    SENDS_CAN_WAIT = True

    class Config(Device.Config):
        pixel_count: Annotated[int, OutputSetting()] = Field(2, ge=1)

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self.outputs: list[SlowOutput] = []
        # Holds the sender before it takes device_lock, while it is clear.
        self.gate = threading.Event()
        self.gate.set()

    @override
    def _send_waiting(self, waiting: WaitingFrame[SlowOutput]) -> None:
        self.gate.wait(WAIT_S)
        super()._send_waiting(waiting)

    @override
    async def _prepare(self, preparation: Preparation) -> None:
        pass

    @override
    async def _connect(self, attempt: OpenAttempt) -> SlowOutput:
        self.outputs.append(SlowOutput())
        return self.outputs[-1]

    @override
    async def _disconnect(self, output: SlowOutput) -> None:
        output.close()


async def strip() -> SerialStrip:
    """A strip on the test's running loop, its output open."""
    config = SerialStrip.Config.model_validate({"name": "strip", "pixel_count": 2})
    device = SerialStrip(device_context(), config)
    device.activate()
    await settle(device)
    return device


def frame(value: float) -> NDArray[np.float64]:
    return np.full((2, 3), value, dtype=np.float64)


def test_every_device_class_says_whether_its_sends_can_wait() -> None:
    RegistryLoader(MagicMock(), Device, "ledfx.devices")
    for cls in Device.registry().values():
        said = [
            c for c in cls.__mro__ if c is not Device and "SENDS_CAN_WAIT" in vars(c)
        ]
        assert said, f"{cls.__name__} doesn't say whether its sends can wait"

    waiting = {name for name, cls in Device.registry().items() if cls.SENDS_CAN_WAIT}
    assert waiting == {
        "adalight",
        "hue",
        "launchpad",
        "open_pixel_control",
        "openrgb",
        "rpi_ws281x",
        "spi_ws281x",
        "zengee",
    }


async def test_a_flush_returns_while_the_send_waits() -> None:
    device = await strip()
    output = device.outputs[0]
    output.hold()

    started = time.perf_counter()
    device.flush(frame(1))
    output.wait_for("sending 1")
    device.flush(frame(2))
    took = time.perf_counter() - started

    output.release()
    output.wait_for("sent 2")
    assert took < 1.0
    assert output.sent_on == ["Sender: strip", "Sender: strip"]


async def test_the_sender_sends_the_newest_frame() -> None:
    device = await strip()
    output = device.outputs[0]
    output.hold()

    device.flush(frame(1))
    output.wait_for("sending 1")
    device.flush(frame(2))
    device.flush(frame(3))
    output.release()
    output.wait_for("sent 3")

    assert output.sent() == ["sent 1", "sent 3"]
    # The frame that was replaced doesn't keep the output open.
    device.deactivate()
    await settle(device)
    assert output.happened[-1] == "closed"


async def test_the_frame_is_a_copy() -> None:
    device = await strip()
    output = device.outputs[0]
    output.hold()
    drawn = frame(1)

    device.flush(drawn)
    output.wait_for("sending 1")
    device.flush(drawn)
    drawn[:] = 5  # the next frame is drawn into the same buffer
    output.release()

    output.wait_until_sent(2)
    assert output.sent() == ["sent 1", "sent 1"]


async def test_the_black_frame_goes_out_before_the_output_closes() -> None:
    device = await strip()
    output = device.outputs[0]
    device.gate.clear()
    sender = device._frame_sender
    assert sender is not None

    device.flush(frame(0))
    device.deactivate()
    output.happened.append("deactivated")
    device.gate.set()
    await settle(device)

    assert output.happened == ["deactivated", "sending 0", "sent 0", "closed"]
    assert sender.join(WAIT_S), "the sender ends once it has sent the last frame"


async def test_a_frame_handed_over_after_the_black_one_is_dropped() -> None:
    """A drawing thread that was late: it took the output before the
    deactivate, and hands its frame over after it."""
    device = await strip()
    output = device.outputs[0]
    device.gate.clear()
    sender = device._frame_sender
    late = device._supervisor.start_send()
    assert sender is not None and late is not None

    device.flush(frame(0))
    device.deactivate()
    sender.hand_over(WaitingFrame(frame(7), late))
    device.gate.set()
    # Closed: the dropped frame doesn't keep the output open.
    await settle(device)

    assert output.happened == ["sending 0", "sent 0", "closed"]


async def test_a_frame_drawn_for_an_older_config_is_not_sent() -> None:
    device = await strip()
    output = device.outputs[0]
    output.hold()

    device.flush(frame(1))
    output.wait_for("sending 1")
    device.flush(frame(2))
    device._supervisor.config_changed()
    output.release()
    await settle(device)

    assert output.sent() == ["sent 1"]
    assert output.happened[-1] == "closed"


async def test_the_config_can_not_change_during_a_send() -> None:
    """A config change takes device_lock."""
    device = await strip()
    output = device.outputs[0]
    output.hold()
    device.flush(frame(1))
    output.wait_for("sending 1")

    assert not device.device_lock.acquire(timeout=0.05)

    output.release()
    assert device.device_lock.acquire(timeout=WAIT_S)
    device.device_lock.release()


async def test_sends_that_fail_are_logged_once_and_the_next_goes_out(
    caplog: pytest.LogCaptureFixture,
) -> None:
    device = await strip()
    output = device.outputs[0]
    output.failure = RuntimeError("a bug in the driver")

    with caplog.at_level(logging.ERROR, logger="ledfx.devices"):
        flush_and_wait(device, frame(1))
        output.failure = RuntimeError("a bug in the driver")
        flush_and_wait(device, frame(2))
        flush_and_wait(device, frame(3))

    assert output.sent() == ["sent 3"]
    # At most every 5 s, not for each frame.
    (error,) = logged(caplog, "ledfx.devices", logging.ERROR)
    assert "strip" in error.getMessage()
    device.deactivate()
    await settle(device)
    assert output.happened[-1] == "closed"


@pytest.mark.parametrize(
    "failure", [OutputLost("the cable is out"), RuntimeError("a bug in the driver")]
)
async def test_a_deleted_device_does_not_say_that_its_last_send_failed(
    failure: Exception,
) -> None:
    device = await strip()
    output = device.outputs[0]
    events = device._context.events
    assert isinstance(events, RecordingEvents)
    output.hold()
    output.failure = failure
    device.flush(frame(1))
    output.wait_for("sending 1")
    events.fired.clear()

    # As DeviceManager.destroy() does, while the frame is still being sent.
    device.mark_deleted()
    threading.Timer(0.1, output.release).start()  # the shutdown waits for it
    await device.async_shutdown()

    assert output.failure is None  # the send did fail
    assert events.fired == []


async def test_shutdown_ends_the_sender() -> None:
    device = await strip()
    sender = device._frame_sender
    assert sender is not None

    await device.async_shutdown()

    assert sender.join(WAIT_S)
    assert device.outputs[0].happened == ["closed"]


async def test_an_activate_after_shutdown_starts_no_sender() -> None:
    device = await strip()
    await device.async_shutdown()

    device.activate()

    assert device._frame_sender is None


@BaseRegistry.no_registration
class UdpStrip(SerialStrip):
    """A strip whose sends never wait."""

    SENDS_CAN_WAIT = False


async def test_a_device_whose_sends_never_wait_sends_on_the_caller() -> None:
    config = UdpStrip.Config.model_validate({"name": "strip", "pixel_count": 2})
    device = UdpStrip(device_context(), config)
    device.activate()
    await settle(device)
    device.flush(frame(1))
    assert device.outputs[0].sent_on == [threading.current_thread().name]


async def test_the_black_of_a_pause_replaces_a_lit_frame_that_waits() -> None:
    device = await strip()
    output = device.outputs[0]
    output.hold()
    device.flush(frame(1))
    output.wait_for("sending 1")
    device.flush(frame(2))

    started = time.perf_counter()
    assert device.send_black() is not None
    took = time.perf_counter() - started
    assert took < 1.0

    output.release()
    output.wait_for("sent 0")
    assert "sent 2" not in output.happened
    await device.async_shutdown()
