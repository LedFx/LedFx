"""The output lifecycle every Device follows: activate and deactivate say
whether output is wanted, the supervisor opens and closes it on the loop,
and flush sends through whatever output is open."""

import asyncio
import inspect
import threading
from types import MethodType
from typing import Annotated

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import Device, DeviceManager, Preparation
from ledfx.devices.context import DeviceContext
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputLost,
    OutputNotReady,
    OutputSupervisor,
)
from ledfx.utils import BaseRegistry
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import (
    settle,
    use_fast_retries,
)
from tests.test_utilities.fake_ledfx import fake_ledfx

# Seconds a test waits for the first retry, which comes after 1 s.
RETRY_WAIT_S = 3
# The methods every device inherits unchanged from Device.
TEMPLATE_METHODS = (
    "activate",
    "deactivate",
    "flush",
    "online",
    "is_active",
    "async_shutdown",
    "_stop_output",
)


class RecordingOutput:
    """An output that keeps the frames it is sent."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.frames: list[NDArray[np.generic]] = []
        self.closed = False
        # Raised by the next send, when set.
        self.failure: OutputLost | None = None

    def send(self, frame: NDArray[np.generic]) -> None:
        if self.failure is not None:
            raise self.failure
        self.frames.append(frame.copy())

    def close(self) -> None:
        self.closed = True


@BaseRegistry.no_registration
class StripDevice(Device[RecordingOutput]):
    """A device that records each lifecycle step it is asked to take."""

    class Config(Device.Config):
        pixel_count: Annotated[int, OutputSetting()] = Field(2, ge=1)

    config = TypedConfig(Config)

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self.steps: list[str] = []
        self.opened: list[RecordingOutput] = []
        self.prepare_errors: list[Exception] = []
        self.connect_errors: list[Exception] = []
        # Whether it connects before preparing, from its stored config.
        self.connects_before_preparing = False
        # Seconds between probes while its output is published, if any.
        self.probe_period_s: float | None = None

    @override
    async def _prepare(self, preparation: Preparation) -> None:
        self.steps.append("prepare")
        if self.prepare_errors:
            raise self.prepare_errors.pop(0)

    @override
    def _can_connect_before_preparing(self) -> bool:
        return self.connects_before_preparing

    @override
    def _probe_period(self) -> float | None:
        return self.probe_period_s

    @override
    async def _connect(self, attempt: OpenAttempt) -> RecordingOutput:
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        output = RecordingOutput(len(self.opened) + 1)
        self.opened.append(output)
        self.steps.append(f"connect {output.number}")
        return output

    @override
    async def _disconnect(self, output: RecordingOutput) -> None:
        self.steps.append(f"disconnect {output.number}")
        output.close()

    @override
    async def _drain(self) -> None:
        self.steps.append("drain")


def strip() -> StripDevice:
    """A strip device on the test's running loop."""
    config = StripDevice.Config.model_validate({"name": "strip", "pixel_count": 2})
    return StripDevice(device_context(), config)


def frame(value: int = 1) -> NDArray[np.float64]:
    return np.full((2, 3), value, dtype=np.float64)


async def test_activate_opens_the_output_and_flush_sends_to_it() -> None:
    device = strip()
    device.activate()
    assert device.is_active()
    await settle(device)
    assert device.steps == ["prepare", "connect 1"]
    device.flush(frame(7))
    assert len(device.opened[0].frames) == 1 and device.online


async def test_frames_are_dropped_while_no_output_is_open() -> None:
    device = strip()
    device.activate()
    device.flush(frame())
    await settle(device)
    assert device.opened[0].frames == []


async def test_an_output_opened_for_an_older_config_gets_no_frames() -> None:
    device = strip()
    device.activate()
    await settle(device)
    device.update_config({"pixel_count": 3})
    # A frame rendered for the new pixel count, before the output reopens.
    device.flush(np.ones((3, 3)))
    assert device.opened[0].frames == []
    await settle(device)
    device.flush(np.ones((3, 3)))
    assert len(device.opened[1].frames) == 1


@BaseRegistry.no_registration
class RenderingDuringUpdate(StripDevice):
    """A strip whose config_updated, which update_config calls while it
    holds device_lock and before it reopens the output, starts a render
    thread that flushes a frame for the new config, and gives it half a
    second to get the frame out."""

    render: threading.Thread | None = None

    @override
    def config_updated(self, config: StripDevice.Config) -> None:
        super().config_updated(config)
        self.render = threading.Thread(target=self.flush, args=(np.ones((3, 3)),))
        self.render.start()
        self.render.join(0.5)


async def test_the_old_output_gets_no_frame_once_the_new_config_is_visible() -> None:
    config = StripDevice.Config.model_validate({"name": "strip", "pixel_count": 2})
    device = RenderingDuringUpdate(device_context(), config)
    device.activate()
    await settle(device)
    device.update_config({"pixel_count": 3})
    assert device.render is not None
    device.render.join(2)
    assert device.opened[0].frames == []
    await settle(device)
    assert device.steps == ["prepare", "connect 1", "disconnect 1", "connect 2"]


async def test_a_probed_output_setting_reopens_the_output() -> None:
    # A probe (WLED reading its LED count) stores what it found with
    # _set_config_values: a changed output setting reopens the output.
    device = strip()
    device.activate()
    await settle(device)
    device._set_config_values(pixel_count=2)
    await settle(device)
    assert device.steps == ["prepare", "connect 1"]
    device._set_config_values(pixel_count=3)
    await settle(device)
    assert device.steps == ["prepare", "connect 1", "disconnect 1", "connect 2"]
    device.flush(np.ones((3, 3)))
    assert len(device.opened[1].frames) == 1


class DeactivateDuringActivate:
    """Stands in for OutputSupervisor.want: before the real want runs,
    another thread deactivates the device, and is given a moment to get
    in between activate's two steps. Set as the class's want, it is
    bound to each supervisor as a method is (__get__)."""

    def __init__(self, device: StripDevice) -> None:
        self.device = device
        self.real_want = OutputSupervisor.want

    def __get__(
        self, supervisor: OutputSupervisor, owner: type[OutputSupervisor]
    ) -> MethodType:
        return MethodType(self.want, supervisor)

    def want(self, supervisor: OutputSupervisor) -> None:
        deactivating = threading.Thread(target=self.device.deactivate)
        deactivating.start()
        deactivating.join(timeout=0.2)
        self.real_want(supervisor)
        self.deactivating = deactivating


async def test_a_deactivate_during_an_activate_leaves_the_device_inactive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = strip()
    interleaving = DeactivateDuringActivate(device)
    monkeypatch.setattr(OutputSupervisor, "want", interleaving)
    device.activate()
    interleaving.deactivating.join(timeout=2)
    # The deactivate came last: the device must not be left wanting
    # output with no buffer to assemble frames in.
    assert not device.is_active()
    device.update_pixels("strip", [(frame(), 0, 0)])
    await settle(device)


async def test_deactivate_closes_the_output() -> None:
    device = strip()
    device.activate()
    await settle(device)
    device.deactivate()
    await settle(device)
    assert device.steps[-1] == "disconnect 1" and device.opened[0].closed
    assert not device.is_active()


async def test_a_change_to_an_output_setting_reopens_the_output() -> None:
    device = strip()
    device.activate()
    await settle(device)
    device.update_config({"name": "renamed"})
    await settle(device)
    assert device.steps == ["prepare", "connect 1"]
    device.update_config({"pixel_count": 3})
    await settle(device)
    # Preparing is done once, not for every config change.
    assert device.steps == ["prepare", "connect 1", "disconnect 1", "connect 2"]
    device.flush(np.ones((3, 3)))
    assert len(device.opened[1].frames) == 1


async def test_a_failed_prepare_takes_the_device_offline_and_is_retried() -> None:
    device = strip()
    device.prepare_errors = [OutputNotReady("bridge not found")]
    device.activate()
    await settle(device)
    assert device.steps == ["prepare"] and not device.online
    assert device.is_active()
    async with asyncio.timeout(RETRY_WAIT_S):
        while not device.opened:
            await asyncio.sleep(0.01)
    await settle(device)
    assert device.steps == ["prepare", "prepare", "connect 1"] and device.online


@pytest.mark.parametrize(
    ("probe_period", "steps_when_wanted_again"),
    [(60.0, ["connect 2", "prepare"]), (None, ["connect 2"])],
)
async def test_a_device_that_probes_is_probed_again_each_time_it_is_wanted(
    probe_period: float | None, steps_when_wanted_again: list[str]
) -> None:
    # Prepared when first wanted, then idle: a device that is probed
    # while it streams may have changed meanwhile (a reflashed WLED), so
    # it is probed again behind its next output, not a period later.
    device = strip()
    device.connects_before_preparing = True
    device.probe_period_s = probe_period
    device.activate()
    await settle(device)
    device.deactivate()
    await settle(device)
    assert device.steps == ["connect 1", "prepare", "disconnect 1"]
    device.activate()
    await settle(device)
    async with asyncio.timeout(2):
        while len(device.steps) < 3 + len(steps_when_wanted_again):
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    assert device.steps[3:] == steps_when_wanted_again
    await device.async_shutdown()


async def test_a_device_that_connects_first_streams_and_is_offline_while_its_prepare_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    device = strip()
    device.connects_before_preparing = True
    device.prepare_errors = [OutputNotReady("no answer")] * 2
    device.activate()
    await settle(device)
    assert device.steps[:2] == ["connect 1", "prepare"]
    device.flush(frame())
    assert len(device.opened[0].frames) == 1
    async with asyncio.timeout(RETRY_WAIT_S):
        # Its sends go out, but nothing says the device answers.
        while device.online:
            await asyncio.sleep(0.01)
        while device.steps.count("prepare") < 3:
            await asyncio.sleep(0.01)
        while not device.online:
            await asyncio.sleep(0.01)
    assert len(device.opened) == 1
    # Prepared now: the next open neither prepares nor waits for it.
    device.deactivate()
    await settle(device)
    device.activate()
    await settle(device)
    assert device.steps[-1] == "connect 2"
    assert device.steps.count("prepare") == 3
    device.deactivate()
    await settle(device)


async def test_a_lost_output_is_closed_and_reopened() -> None:
    device = strip()
    device.activate()
    await settle(device)
    first = device.opened[0]
    first.failure = OutputLost("connection reset")
    device.flush(frame())
    assert not device.online
    async with asyncio.timeout(RETRY_WAIT_S):
        while len(device.opened) < 2:
            await asyncio.sleep(0.01)
    await settle(device)
    # Online again once a frame goes through the new output.
    assert first.closed and not device.online
    device.flush(frame())
    assert len(device.opened[1].frames) == 1 and device.online


async def test_shutdown_closes_the_output_then_drains() -> None:
    device = strip()
    device.activate()
    await settle(device)
    await device.async_shutdown()
    assert device.steps == ["prepare", "connect 1", "disconnect 1", "drain"]


def test_every_device_keeps_the_template_methods() -> None:
    for cls in [*Device.registry().values(), StripDevice]:
        for name in TEMPLATE_METHODS:
            assert getattr(cls, name) is getattr(Device, name), (cls, name)


def test_the_template_methods_are_final() -> None:
    """A type checker refuses a device that overrides one."""
    for name in TEMPLATE_METHODS:
        member = inspect.getattr_static(Device, name)
        if isinstance(member, property):
            member = member.fget
        assert getattr(member, "__final__", False), name


async def test_a_removed_device_is_shut_down() -> None:
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    context = device_context()
    devices = DeviceManager(core, context)
    core.devices = devices
    device = devices.create(
        id="dummy",
        type="dummy",
        config={"name": "dummy", "pixel_count": 2},
        context=context,
    )
    assert isinstance(device, DummyDevice)
    device.activate()
    await settle(device)
    assert device.is_active()
    devices.destroy("dummy")
    # Nothing else stops it once it leaves the registry: its output and
    # its background work stop with it.
    async with asyncio.timeout(2):
        while device.is_active():
            await asyncio.sleep(0.01)
