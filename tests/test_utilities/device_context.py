"""A real DeviceContext for device tests (ledfx/devices/context.py).

device_context() builds one on the test's running loop, with a real
event bus that records what it fires, settings a test can set, and a
dict of virtuals a test fills. No mock of the core is involved.
"""

import asyncio
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from unittest.mock import MagicMock

from typing_extensions import override

from ledfx.configuration.models import DeviceEntry
from ledfx.devices.context import CoreSettings, DeviceContext, KnownLights
from ledfx.events import Event, Events
from ledfx.found import FoundList
from ledfx.virtuals import Virtual


@dataclass
class _LoopOwner:
    """What Events needs of the core: the loop it delivers events on."""

    loop: asyncio.AbstractEventLoop


class RecordingEvents(Events):
    """A real event bus that also keeps every event fired, in order, at
    the moment it is fired: listeners run later, on the loop. A test that
    must look at the device while it fires sets check_on_fire, which is
    called in the firing thread, before the event is recorded."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__(_LoopOwner(loop))
        self.fired: list[Event] = []
        self.check_on_fire: Callable[[Event], None] | None = None

    @override
    def fire_event(self, event: Event) -> None:
        if self.check_on_fire is not None:
            self.check_on_fire(event)
        self.fired.append(event)
        super().fire_event(event)


@dataclass
class TestSettings:
    """DeviceSettings a test sets directly."""

    __test__ = False  # not a pytest test class

    flush_on_deactivate: bool = True
    create_segments: bool = False
    openrgb_create_segments: bool = False


class DeviceEntriesById:
    """The stored device entries a device may write, filled by the test."""

    def __init__(self) -> None:
        self.by_id: dict[str, DeviceEntry] = {}
        self.saves_requested = 0
        self.replaced = False

    def device_entry(self, id: str) -> DeviceEntry | None:
        return self.by_id.get(id)

    def request_save(self) -> None:
        self.saves_requested += 1


class VirtualsById:
    """The virtuals a device may look up, filled by the test."""

    def __init__(self) -> None:
        self.by_id: dict[str, Virtual] = {}

    def get(self, virtual_id: str, /) -> Virtual | None:
        return self.by_id.get(virtual_id)


@dataclass
class TestDeviceContext:
    """A DeviceContext and the parts a test reaches into."""

    __test__ = False  # not a pytest test class

    context: DeviceContext
    events: RecordingEvents
    settings: TestSettings
    virtuals: VirtualsById
    entries: DeviceEntriesById


class _LightsOf:
    """The core's found list: a test can put another one there later."""

    def __init__(self, core: MagicMock) -> None:
        self._core = core

    async def is_another_light(
        self, type_id: str, device_id: str, hardware_id: str, answers: str
    ) -> bool:
        found: FoundList = self._core.found
        return await found.is_another_light(type_id, device_id, hardware_id, answers)

    def ids_beside(self, device_id: str) -> frozenset[str]:
        found: FoundList = self._core.found
        return found.ids_beside(device_id)

    def is_anothers(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        found: FoundList = self._core.found
        return found.is_anothers(type_id, device_id, hardware_id, address)

    def has_left(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        found: FoundList = self._core.found
        return found.has_left(type_id, device_id, hardware_id, address)


class NoOtherLights:
    """KnownLights that knows none: what answers is the device's light."""

    async def is_another_light(
        self, type_id: str, device_id: str, hardware_id: str, answers: str
    ) -> bool:
        return False

    def ids_beside(self, device_id: str) -> frozenset[str]:
        return frozenset()

    def is_anothers(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        return False

    def has_left(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        return False


class ToldLights(NoOtherLights):
    """What a test says of the light at a device's address."""

    def __init__(self) -> None:
        self.is_the_light_of_another = False
        self.device_has_left = False

    @override
    def is_anothers(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        return self.is_the_light_of_another

    @override
    def has_left(
        self, type_id: str, device_id: str, hardware_id: str | None, address: str
    ) -> bool:
        return self.device_has_left


def context_of_core(core: MagicMock) -> DeviceContext:
    """The context LedFxCore builds for its devices, from a fake core's
    parts: its events, loop, executor, config, virtuals and store. The
    core's virtuals must be in place first."""
    return DeviceContext(
        events=core.events,
        loop=core.loop,
        executor=core.thread_executor,
        settings=CoreSettings(core),
        virtuals=core.virtuals,
        entries=core.config_store,
        lights=_LightsOf(core),
    )


def device_context_parts(
    settings: TestSettings | None = None,
    executor: Executor | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
    lights: KnownLights | None = None,
) -> TestDeviceContext:
    """A DeviceContext on loop (the test's running loop unless given) and
    executor (the loop's default one unless given), with the parts a test
    sets or inspects. Without a loop, call it from an async test."""
    if loop is None:
        loop = asyncio.get_running_loop()
    events = RecordingEvents(loop)
    chosen_settings = settings if settings is not None else TestSettings()
    virtuals = VirtualsById()
    entries = DeviceEntriesById()
    context = DeviceContext(
        events=events,
        loop=loop,
        executor=executor,
        settings=chosen_settings,
        virtuals=virtuals,
        entries=entries,
        lights=NoOtherLights() if lights is None else lights,
    )
    return TestDeviceContext(context, events, chosen_settings, virtuals, entries)


def device_context(
    settings: TestSettings | None = None,
    executor: Executor | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
    lights: KnownLights | None = None,
) -> DeviceContext:
    """A DeviceContext for a device under test: loop (the test's running
    loop unless given), its executor (the loop's default one unless
    given), default settings unless given, and no virtuals. Without a loop,
    call it from an async test."""
    return device_context_parts(settings, executor, loop, lights).context
