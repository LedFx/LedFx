"""A fake core running the real VirtualManager and EffectRegistry.

Devices are small fakes. Tests that activate a virtual disable its render
thread (``no_render``) so nothing races the responses they record, and call
``stop_virtuals()`` afterwards to join effect threads and cancel timers.
"""

import asyncio
import sys
import threading
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.assets import AssetWork
from ledfx.configuration.fields import (
    EnumSource,
    LiveIds,
    VirtualId,
    get_enum_source,
    register_enum_source,
)
from ledfx.configuration.models import EffectPart, Venue, VirtualEntry
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import Device, MatrixShape
from ledfx.drafts import Drafts
from ledfx.effect_builder.pictures import PictureLibrary
from ledfx.effects import EffectRegistry
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.errors import NotFound
from ledfx.events import Event, Events, VirtualRemovedEvent
from ledfx.flashes import Flashes
from ledfx.names import name_and_id
from ledfx.preset_manager import PresetManager
from ledfx.saved_effects import SavedEffects
from ledfx.temporary_effects import TemporaryEffects
from ledfx.venues import rainbow_pads
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.fake_ledfx import (
    core_device_frames,
    fake_ledfx,
    give_audio_source,
)


class FakeDevice:
    """Enough of a Device for virtuals: segments, activation, pixel writes."""

    type = "fake"
    shows_pattern = False
    matrix_shape: MatrixShape | None = None

    def __init__(self, ledfx: MagicMock, device_id: str, pixel_count: int) -> None:
        self._ledfx = ledfx
        self.id = device_id
        self.name = device_id
        self.pixel_count = pixel_count
        self.max_refresh_rate = 60
        self.lock = threading.Lock()
        self._active = False
        self.segments: list[tuple[str, int, int]] = []
        self.frames = 0
        self.shown: NDArray[np.float64] | None = None

    def shown_frame(self) -> NDArray[np.float64] | None:
        return self.shown

    @property
    def log_name(self) -> str:
        return name_and_id(self.name, self.id)

    def is_active(self) -> bool:
        return self._active

    def activate(self) -> None:
        self._active = True

    def sends_others_with(self, virtual: Virtual) -> bool:
        return False

    def turn_unused_pixels_black(self) -> None:
        """No pixel buffer, so nothing to turn black."""

    def flush_cleared_frame(self) -> None:
        """No pixel buffer, so nothing cleared to send."""

    def deactivate(self) -> None:
        self._active = False

    def overlapping_virtuals(
        self, virtual_id: str, pixel_ranges: Sequence[tuple[int, int]]
    ) -> set[str]:
        """The other registered virtuals sharing a pixel with pixel_ranges."""
        overlapping: set[str] = set()
        for other_id, segment_start, segment_end in self.segments:
            if other_id == virtual_id:
                continue
            for start_pixel, end_pixel in pixel_ranges:
                if segment_start <= end_pixel and start_pixel <= segment_end:
                    overlapping.add(other_id)
        return overlapping

    def add_segments_batch(
        self, virtual_id: str, segments: Sequence[tuple[int, int]]
    ) -> None:
        self.segments += [(virtual_id, start, end) for start, end in segments]

    def clear_virtual_segments(self, virtual_id: str) -> None:
        self.segments = [s for s in self.segments if s[0] != virtual_id]

    def update_pixels(
        self, virtual_id: str, data: object, copy_sent_frame: bool = False
    ) -> None:
        """Count the frame; sends none, so returns no sent frame."""
        self.frames += 1


class FakeDeviceManager:
    """The device registry's lookups over FakeDevice objects."""

    def __init__(self, *devices: FakeDevice) -> None:
        self._objects = {device.id: device for device in devices}
        self.lights_off = False

    def get(self, device_id: str) -> FakeDevice | None:
        return self._objects.get(device_id)

    def get_or_raise(self, device_id: str) -> FakeDevice:
        """All its devices are loaded."""
        if device_id not in self._objects:
            raise NotFound("Device", device_id)
        return self._objects[device_id]

    def values(self) -> list[FakeDevice]:
        return list(self._objects.values())

    def destroy(self, device_id: str) -> None:
        del self._objects[device_id]

    def classes(self) -> dict[str, type[Device]]:
        """The found list looks for no types here."""
        return {}

    def end_patterns(self) -> None:
        """A FakeDevice shows no test pattern."""

    def set_lights_off(self, off: bool) -> None:
        """Nothing is sent to a FakeDevice: only the state changes."""
        self.lights_off = off

    def is_kept_dark(self, device: FakeDevice) -> bool:
        return False

    def keep_dark(self) -> None:
        """A FakeDevice stays black by itself."""

    def end_dark(self) -> None:
        """See keep_dark."""

    def ids(self) -> list[str]:
        return list(self._objects)

    def names(self) -> dict[str, str]:
        return {device.id: device.name for device in self.values()}

    def enum_source(self) -> EnumSource:
        return EnumSource(options=self.ids, validate=LiveIds("device", self.ids))


@dataclass(frozen=True)
class CoreIds:
    """The ids of what install_virtuals and seed_standard make."""

    strip: str = "strip"
    matrix_device: str = "matrix"
    bird: str = "dj bird"
    mirror: str = "mirror"
    empty: str = "empty"
    matrix: str = "matrix"


# Short ones, for the managers and v1: they take any id.
PLAIN_IDS = CoreIds()


def install_virtuals(ledfx: MagicMock, ids: CoreIds = PLAIN_IDS) -> MagicMock:
    """Give a fake_ledfx() core devices "strip" (50 px) and "matrix" (64 px),
    colors, gradients, the real EffectRegistry, the real PresetManager and
    the real VirtualManager (which builds its own TemporaryEffects).

    Its audio source is a stub of the class audio effects expect, or the
    first audio effect would make the audio service start a real source
    that opens a PortAudio stream: one stream for the whole run, which saves
    the config whenever it opens and closes 5 s after its last effect ends."""
    ledfx.devices = FakeDeviceManager(
        FakeDevice(ledfx, ids.strip, 50), FakeDevice(ledfx, ids.matrix_device, 64)
    )
    ledfx.effects = EffectRegistry(ledfx)
    source = MagicMock(spec=AudioAnalysisSource)
    source.input_problem.return_value = None
    give_audio_source(ledfx, source)
    ledfx.presets = PresetManager(ledfx)
    ledfx.asset_work = AssetWork()
    ledfx.pictures = PictureLibrary(ledfx)
    ledfx.saved_effects = SavedEffects(ledfx)
    ledfx.drafts = Drafts(ledfx)
    ledfx.flashes = Flashes(ledfx)
    ledfx.virtuals = VirtualManager(ledfx, core_device_frames(ledfx))
    return ledfx


def temporary_effects_of(ledfx: MagicMock) -> TemporaryEffects:
    """The TemporaryEffects the core's VirtualManager owns, for tests to
    look inside."""
    return ledfx.virtuals._temporary_effects


def add_virtual(
    ledfx: MagicMock,
    virtual_id: str,
    name: str,
    segments: list[list[object]],
    *,
    is_device: str | bool = False,
    effect: Mapping[str, object] | None = None,
    effects: Mapping[str, Mapping[str, object]] | None = None,
    part_of: Mapping[str, object] | None = None,
) -> Virtual:
    """Add a virtual the way a config load does (its entry, then the object).

    effect/effects are stored entries ({"type": ..., "config": ...}); a stored
    effect of a registered type starts running."""
    entry = VirtualEntry.model_validate(
        {
            "id": virtual_id,
            "config": {"name": name},
            "segments": segments,
            "is_device": is_device,
            "effect": effect,
            "effects": effects or {},
            "part_of": part_of,
        }
    )
    ledfx.config.virtuals.append(entry)
    ledfx.virtuals.create_from_config([entry])
    virtual = ledfx.virtuals.get(virtual_id)
    assert virtual is not None
    return virtual


def reload_virtual(ledfx: MagicMock, virtual_id: str) -> Virtual:
    """Restart one virtual from its stored entry, as a restart of LedFx would."""
    virtual = ledfx.virtuals.get_or_raise(VirtualId(virtual_id))
    stored = virtual.entry
    assert stored is not None
    stored = stored.model_copy(deep=True)
    virtual.deactivate()
    ledfx.virtuals.destroy(virtual_id)
    ledfx.virtuals.create_from_config([stored])
    return ledfx.virtuals.get_or_raise(VirtualId(virtual_id))


def seed_standard(ledfx: MagicMock, ids: CoreIds = PLAIN_IDS) -> None:
    """The virtuals most tests share:
    - "dj bird": all of strip (an id with a space);
    - "mirror": the first 10 px of strip (streams while dj bird runs);
    - "empty": no segments;
    - "matrix": the matrix device's own virtual."""
    add_virtual(ledfx, ids.bird, "dj bird", [[ids.strip, 0, 49, False]])
    add_virtual(ledfx, ids.mirror, "Mirror", [[ids.strip, 0, 9, False]])
    add_virtual(ledfx, ids.empty, "Empty", [])
    add_virtual(
        ledfx,
        ids.matrix,
        "matrix",
        [[ids.matrix_device, 0, 63, False]],
        is_device=ids.matrix_device,
    )


def add_venue(ledfx: MagicMock, venue_id: str, name: str, rows: int, cols: int) -> None:
    """Store an empty venue under an id that the test knows."""
    pads = rainbow_pads(rows, cols)
    ledfx.config.venues[venue_id] = Venue(name=name, color_pads=pads)


def deliver_events(ledfx: MagicMock) -> None:
    """Swap the core's mocked events for real ones on the running loop.

    As in LedFx, a listener runs on a later turn of the loop, after the
    call that fired the event has returned: await asyncio.sleep(0) to let
    it run. Call from an async test, before creating the managers whose
    listeners the test needs."""
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events = Events(ledfx)


def saves_and_removals(ledfx: MagicMock) -> list[str]:
    """From now on, record in order each save the core is asked for
    ("save") and each VirtualRemovedEvent it fires ("removed <id>")."""
    record: list[str] = []

    def save_requested() -> None:
        record.append("save")

    def event_fired(event: Event) -> None:
        if isinstance(event, VirtualRemovedEvent):
            record.append(f"removed {event.virtual_id}")

    ledfx.config_store.request_save.side_effect = save_requested
    ledfx.events.fire_event.side_effect = event_fired
    return record


def enter_safe_mode(ledfx: MagicMock) -> None:
    ledfx.config_store.error = "config.json is not valid JSON"


def draw_segments(monkeypatch: pytest.MonkeyPatch, *, at_once: bool) -> None:
    """Have every virtual whose segments are set from here on send its frames
    the one way or the other, however many segments it has. Call it first."""
    monkeypatch.setattr(
        "ledfx.virtuals.AT_ONCE_FROM_SEGMENTS", 1 if at_once else sys.maxsize
    )
    monkeypatch.setattr("ledfx.virtuals.AT_ONCE_BELOW_PIXELS_A_SEGMENT", sys.maxsize)


def no_render(virtual: Virtual) -> None:
    """Stands in for Virtual.draw_frame: no frames, no races."""


def stop_virtuals(ledfx: MagicMock) -> None:
    """Join every effect thread, including those of effects whose virtual
    was deleted mid-transition."""
    for virtual in list(ledfx.virtuals.values()):
        virtual._active = False
    for effect in list(ledfx.effects.values()):
        if effect.is_active:
            effect._deactivate()


def running_core(
    monkeypatch: pytest.MonkeyPatch, ids: CoreIds = PLAIN_IDS
) -> Iterator[MagicMock]:
    """Fixture body: a core with seed_standard() virtuals and no render threads.

    Its virtuals, devices, colors and gradients are enum sources, as
    LedFxCore registers them, so an API write is checked as it is there.

    Use as ``yield from running_core(monkeypatch)`` in a module's fixture."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    ledfx = install_virtuals(fake_ledfx(), ids)
    seed_standard(ledfx, ids)
    sources = {
        "virtuals": ledfx.virtuals.enum_source(),
        "devices": ledfx.devices.enum_source(),
        "colors": ledfx.palette.colors.enum_source(),
        "gradients": ledfx.palette.gradients.enum_source(),
    }
    sources_before = {name: get_enum_source(name) for name in sources}
    for name, source in sources.items():
        register_enum_source(name, source)
    yield ledfx
    for name, source in sources_before.items():
        assert source is not None
        register_enum_source(name, source)
    stop_virtuals(ledfx)
    # As a core does when it stops: what a test left on it is drawn no more.
    assert ledfx.drawing.stop(5), "something is still being drawn"


def cfg(values: Mapping[str, object]) -> PluginConfig:
    """Effect settings as the manager takes them."""
    return PluginConfig.model_validate(values)


def another_light(virtual_id: str, **settings: object) -> EffectPart:
    """A part of a Blender that shows this light."""
    config = {"virtual_id": virtual_id, **settings}
    return EffectPart(type="another_light", config=config)


def lights_shown(parts: Mapping[str, EffectPart]) -> dict[str, object]:
    """The light that each of the parts shows, which are all "Another light"."""
    assert {part.type for part in parts.values()} <= {"another_light"}
    return {name: part.config["virtual_id"] for name, part in parts.items()}


def entry_ids(ledfx: MagicMock) -> list[str]:
    """The ids of the stored virtual entries."""
    return [entry.id for entry in ledfx.config.virtuals]


def entry_names(ledfx: MagicMock) -> list[str]:
    """The names of the stored virtual entries."""
    return [entry.config.name for entry in ledfx.config.virtuals]


def virtual_called(ledfx: MagicMock, name: str) -> Virtual:
    """The virtual with this name: LedFx chose its id."""
    (virtual,) = [v for v in ledfx.virtuals.values() if v.name == name]
    return virtual


def flashes(ledfx: MagicMock, virtual_id: str) -> list[Flash]:
    """The flashes running on a virtual."""
    virtual = ledfx.virtuals.get_or_raise(VirtualId(virtual_id))
    return [o for o in virtual.oneshots if isinstance(o, Flash) and o.active]
