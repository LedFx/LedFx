"""What effects may use of the core: EffectHost.

Every effect receives the whole core as ``ledfx`` and could reach any
manager. EffectHost names the narrow part an effect legitimately uses:
the loop, the event bus, the config (read-only), the audio feed and
read-only lookups. It leaves out ``config_store`` and every manager
command: an effect asks the owning manager, through an event or a lookup,
instead of changing another component's state. ``PreviewSampler`` takes
its host the same way (``_PreviewHost`` in ledfx/preview.py).

Devices no longer receive the core: they get a DeviceContext
(ledfx/devices/context.py), which holds only what they use.

tests/test_plugin_host_boundary.py keeps effects to these members: it
reads them from the Protocols and counts every use outside them.

The effects' ``ledfx`` argument is not typed with EffectHost yet.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Protocol

from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.plugin import PluginConfig
from ledfx.drawing import Drawn
from ledfx.events import Events

if TYPE_CHECKING:
    import aubio

    from ledfx.audio_service import AudioCallback
    from ledfx.devices import Device
    from ledfx.effects.audio import AudioAnalysisSource
    from ledfx.virtuals import Virtual


class VirtualLookup(Protocol):
    """The VirtualManager's read-only lookups."""

    def get(self, virtual_id: str, /) -> Virtual | None:
        """The virtual with this id, or None. Safe from any thread."""
        ...

    def own_virtual(self, device_id: str, /) -> Virtual | None:
        """The device's own virtual (its is_device names the device), or
        None. Safe from any thread."""
        ...

    def values(self) -> Iterable[Virtual]:
        """Every virtual. Loop only: the loop adds and removes them."""
        ...

    def __iter__(self) -> Iterator[str]:
        """Every virtual's id. Loop only, as values."""
        ...


class DeviceLookup(Protocol):
    """The DeviceManager's read-only lookup."""

    def get(self, device_id: str, /) -> Device | None:
        """The device with this id, or None."""
        ...


class PaletteLookup(Protocol):
    """The Palette's read-only lookups."""

    def drawn(self, config: PluginConfig) -> PluginConfig:
        """An effect's config with a value in place of each palette id."""
        ...

    def colors_to_cycle_through(self) -> list[str]:
        """The values of the user's own colors, or of the built-in ones when
        there are none. Safe from any thread."""
        ...


class SoundFeed(Protocol):
    """Where an effect gets the sound from."""

    def subscribe(self, callback: AudioCallback) -> AudioAnalysisSource:
        """Call callback on every audio frame, starting the source if need
        be. Returns the source, to read the analysis from."""
        ...

    def unsubscribe(self, callback: AudioCallback) -> None:
        """Stop calling callback."""
        ...


class AudioFeed(SoundFeed, Protocol):
    """The AudioService as effects use it: subscribe to the audio frames,
    and read the analysis. Safe from any thread."""

    @property
    def min_volume(self) -> float:
        """The volume below which audio counts as silence."""
        ...

    def frequency_domain(self) -> aubio.cvec | None:
        """The latest frame's spectrum, or None without a source."""
        ...

    def tempo_bpm(self) -> float:
        """The tempo the beat tracker hears, in beats per minute."""
        ...

    def tempo_confidence(self) -> float:
        """How sure the beat tracker is of its tempo."""
        ...

    @property
    def stream_active(self) -> bool:
        """Whether an audio stream is open."""
        ...

    @property
    def active_device_name(self) -> str | None:
        """The name of the device the open stream uses, or None."""
        ...


class SongLookup(Protocol):
    """The NowPlayingService's read-only lookup."""

    def with_song(self, text: str, /) -> str:
        """text with the song that plays in place of {title}, {artist} and {album}
        (ledfx/effects/utils/song_text.py). Safe from any thread."""
        ...


class DrawingList(Protocol):
    """What the drawing thread draws (ledfx/drawing.py), for effects that
    change with time on their own. Safe from any thread."""

    def add(self, drawn: Drawn, /) -> None:
        """Draw drawn from now on, until it is removed."""
        ...

    def remove(self, drawn: Drawn, /, timeout: float) -> bool:
        """Draw drawn no more. A draw that runs at that moment is waited for,
        at most until it has run for timeout seconds. Returns whether none runs
        any more."""
        ...


class EffectHost(Protocol):
    """What an effect may use of the core."""

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        """The event loop, to hand work to it from the drawing thread."""
        ...

    @property
    def events(self) -> Events:
        """The event bus, to fire effect events. Safe from any thread."""
        ...

    @property
    def config(self) -> LedFxConfig:
        """The global settings, read-only (the audio and melbank sections)."""
        ...

    @property
    def config_dir(self) -> str:
        """The config directory, where cached images and GIFs are read from."""
        ...

    @property
    def audio_service(self) -> AudioFeed:
        """The audio frames to subscribe to, and the readings: min volume,
        tempo, the stream and its device."""
        ...

    @property
    def drawing(self) -> DrawingList:
        """The drawing thread, to run an effect's steps on."""
        ...

    @property
    def now_playing(self) -> SongLookup:
        """The song that plays, to write it."""
        ...

    @property
    def virtuals(self) -> VirtualLookup:
        """The virtuals, to read another one's frame (Blender, Radial)."""
        ...

    @property
    def devices(self) -> DeviceLookup:
        """The devices, to read the one under the effect's virtual."""
        ...

    @property
    def palette(self) -> PaletteLookup:
        """The saved colors, for effects that cycle through them."""
        ...
