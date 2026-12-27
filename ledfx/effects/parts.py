"""Effects that an effect runs itself, in place of what other lights show: its parts.

A Blender mixes three pictures. Each comes from another light, or from a part: an
effect as any other, but without a light of its own. It runs on the light of the
effect that has it, so it has that light's size, rows, rotation, frequency range
and frame rate, and it is drawn in the same frame.
"""

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from typing_extensions import override

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.plugin import PluginConfig
from ledfx.drawing import Drawn
from ledfx.effects import Effect
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.twod import Twod

if TYPE_CHECKING:
    from ledfx.plugin_host import EffectHost
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)


def image_of(pixels: NDArray[np.floating], rows: int, columns: int) -> Image.Image:
    """The picture that these pixels make in rows. Those after the last full row are
    left out."""
    in_rows = pixels[: rows * columns].reshape((rows, columns, 3))
    return Image.fromarray(in_rows.astype(np.uint8), "RGB")


@Effect.no_registration
class EffectWithParts(Effect):
    """An effect that can run others as its parts.

    It listens to no sound itself: its parts do.

    A part runs only while it is seen: while this effect runs, and the setting of the
    same name names no light. Its lock is taken after this effect's, never before.

    Derive from it directly: Effect.activate calls on_activate, which starts the parts,
    of the direct bases only."""

    def __init__(self, ledfx: "EffectHost", config: Mapping[str, object]) -> None:
        # Replaced, never changed in place: the drawing thread may read it.
        self._parts: Mapping[str, Effect] = {}
        # The settings with which each part failed last, so that it is logged once.
        self._failed_with: dict[str, PluginConfig] = {}
        # What each part showed last, for its preview. Replaced, as _parts is.
        self._shown: Mapping[str, Image.Image] = {}
        super().__init__(ledfx, config)

    @property
    @override
    def parts(self) -> Mapping[str, Effect]:
        """Also those that don't run, as a light is chosen in their place."""
        return self._parts

    def put_part(self, name: str, part: Effect | None, timeout: float = -1) -> bool:
        """Have part in place of the one before it, from the next frame on. None: have
        none there. The other parts run on. Loop only.

        False, and nothing is changed, if this effect's lock isn't free within timeout
        seconds, as a frame that hangs holds it. Raises what starting part raises; the
        one before runs on then."""
        if name not in self.PARTS:
            raise ValueError(f"{self.NAME} has no part {name!r}")
        if part is not None and part.PARTS:
            raise TypeError(f"{part.NAME} can't be a part of another effect")
        if not self.lock.acquire(timeout=timeout):
            return False
        try:
            if part is not None and self._virtual is not None and self._is_seen(name):
                try:
                    part.activate(self._virtual)
                except Exception:
                    self._stop(name, part)
                    raise
            before = self._parts.get(name)
            others = {key: value for key, value in self._parts.items() if key != name}
            self._parts = others if part is None else {**others, name: part}
            self._shown = {
                key: self._shown[key] for key in others if key in self._shown
            }
            self._failed_with.pop(name, None)
        finally:
            self.lock.release()
        if before is not None and before.is_active:
            self._stop(name, before)
        return True

    # ---- on a light

    def on_activate(self, pixel_count: int) -> None:
        assert self._virtual is not None
        self._run_those_seen(self._virtual)

    @override
    def config_updated(self, config: PluginConfig) -> None:
        super().config_updated(config)
        if self._virtual is not None:
            self._run_those_seen(self._virtual)

    @override
    def deactivate(self) -> None:
        for name, part in self._parts.items():
            if part.is_active:
                self._stop(name, part)
        super().deactivate()

    @property
    @override
    def own_draws(self) -> Sequence[Drawn]:
        return tuple(drawn for part in self._parts.values() for drawn in part.own_draws)

    def frequency_range_changed(self) -> None:
        """The light has a new frequency range."""
        for part in self._parts.values():
            if isinstance(part, AudioReactiveEffect):
                part.frequency_range_changed()

    def set_init(self) -> None:
        """The light has other rows, or is turned another way. It calls this between
        two frames."""
        for part in self._parts.values():
            if isinstance(part, Twod):
                part.set_init()

    def light_for(self, name: str) -> VirtualId:
        """The light that is chosen in the place of a part. Empty for none."""
        return getattr(self.config, name)

    def _is_seen(self, name: str) -> bool:
        """Whether a part of this name is, as no light is chosen in its place."""
        return not self.light_for(name)

    def _run_those_seen(self, light: "Virtual") -> None:
        """Start and stop the parts that a change has brought into sight, or out of it.
        One that doesn't start is black. The caller holds self.lock."""
        for name, part in self._parts.items():
            if not self._is_seen(name):
                if part.is_active:
                    self._stop(name, part)
                    self._shown = {k: v for k, v in self._shown.items() if k != name}
            elif not part.is_active:
                try:
                    part.activate(light)
                    self._failed_with.pop(name, None)
                except Exception:
                    if self._fails_anew(name, part):
                        _LOGGER.exception(
                            "Virtual %s: %s, the %s of its %s, did not start",
                            light.log_name,
                            part.name,
                            name,
                            self.name,
                        )
                    self._stop(name, part)

    def _stop(self, name: str, part: Effect) -> None:
        try:
            part._deactivate()
        except Exception:  # the others are to stop all the same
            _LOGGER.exception("%s: its %s did not stop", self.name, name)

    # ---- its pictures

    @property
    def shown_parts(self) -> Mapping[str, Image.Image]:
        """The last picture of each part that runs, as it hangs on the wall. Safe from
        any thread."""
        return self._shown

    def picture_of_part(self, name: str, rows: int, columns: int) -> Image.Image | None:
        """The next frame of a part, as it hangs on the wall. None if there is no such
        part. One that fails is black, and the log says so once until it gets other
        settings. Call it from render."""
        part = self._parts.get(name)
        if part is None:
            return None
        picture = self._next_picture(name, part, rows, columns)
        self._shown = {**self._shown, name: picture}
        return picture

    def _next_picture(
        self, name: str, part: Effect, rows: int, columns: int
    ) -> Image.Image:
        black = Image.new("RGB", (columns, rows))
        if not part.is_active:
            return black  # it didn't start
        try:
            part._render()
            if isinstance(part, Twod):
                picture = part.get_matrix()
                if isinstance(part, AudioReactiveEffect):
                    # The sound that came while it was drawn. get_pixels does this too.
                    part._hear_what_came()
                return picture
            pixels = part.get_pixels()
            assert pixels is not None  # it is active
            return image_of(np.clip(pixels, 0, 255), rows, columns)
        except Exception:
            if self._fails_anew(name, part):
                _LOGGER.exception(
                    "Virtual %s: %s, the %s of its %s, could not be drawn",
                    self._virtual.log_name if self._virtual else None,
                    part.name,
                    name,
                    self.name,
                )
            return black

    def _fails_anew(self, name: str, part: Effect) -> bool:
        """Whether to log that it fails: once, until it gets other settings, as it is
        drawn and started again many times."""
        if self._failed_with.get(name) is part.stored_config:
            return False
        self._failed_with[name] = part.stored_config
        return True
