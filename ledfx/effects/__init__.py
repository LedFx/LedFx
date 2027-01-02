import itertools
import logging
import math
import threading
import timeit
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass

# from ledfx.effects.audio import FREQUENCY_RANGES
from functools import lru_cache
from typing import TYPE_CHECKING, Annotated, ClassVar
from weakref import WeakKeyDictionary

import numpy as np

# numpy loads it when it is first used: that would hold up a frame of all lights.
from numpy.polynomial import Polynomial
from numpy.typing import NDArray
from pydantic import Field, ValidationError
from typing_extensions import override

from ledfx.beat import BEATS_A_SECOND
from ledfx.color import LEDFX_COLORS, hsv_to_rgb, parse_color
from ledfx.configuration.fields import (
    PLAIN_COLORS_ONLY,
    X_LEGACY,
    X_OMIT_DEFAULT,
    CoercedFloat,
    InForms,
    fields_from_source,
    in_forms,
)
from ledfx.configuration.models import EffectEntry, EffectPart
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.effects.settings import BackgroundColor, Blur
from ledfx.effects.utils.blur import blur
from ledfx.effects.utils.frame_memory import FrameMemory
from ledfx.effects.utils.logsec_helper import LogSecHelper
from ledfx.errors import Invalid, told_by, unknown_type
from ledfx.events import EffectUpdatedEvent
from ledfx.messages import Message
from ledfx.palette import palette_ids_in
from ledfx.utils import BaseRegistry, RegistryLoader

if TYPE_CHECKING:
    from ledfx.drawing import Drawn
    from ledfx.effect_builder.saved_type import SavedEffect
    from ledfx.effects.audio import AudioAnalysisSource
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

# Ends the SUMMARY of every effect that can make a whole light flash.
FLASHING_NOTE = (
    "Quick changes of a whole light can harm people with photosensitive epilepsy."
)


class DummyEffect:
    config = PluginConfig()
    _active = True
    is_active = _active
    NAME = name = ""
    logsec = None
    left_out_a_frame = False

    def __init__(self, pixel_count):
        self.pixels = np.zeros((pixel_count, 3))
        self.pixel_count = pixel_count

    def _render(self):
        # we don't need a self.lock as we don't do anything in deactivate
        # self.pixels will be valid while this instance is in scope
        self.render()

    def render(self):
        # we need to clear this each render frame as transitions reuse
        # active effect pixel space
        self.pixels = np.zeros((self.pixel_count, 3))

    def get_pixels(self):
        return self.pixels

    def activate(self, virtual: "Virtual") -> None:
        """Size the placeholder to the virtual, as Effect.activate does; the
        virtual restarts its effect this way when its pixel count changes."""
        self.pixel_count = virtual.effective_pixel_count
        self.pixels = np.zeros((self.pixel_count, 3))
        self._active = True
        self.is_active = True

    def _deactivate(self):
        self.deactivate()

    def deactivate(self):
        self.pixels = None  # Free the numpy array
        self._active = False
        self.is_active = False


def fill_rainbow(pixels: NDArray, initial_hue: float, delta_hue: float) -> NDArray:
    """
    Fills the given pixels with a rainbow effect.

    Args:
        pixels (numpy.ndarray): Array of pixels to be filled with colors.
        initial_hue (float): Initial hue value for the rainbow effect.
        delta_hue (float): Difference in hue between each pixel.

    Returns:
        numpy.ndarray: Array of RGB values representing the rainbow effect.
    """
    sat = 0.95
    val = 1.0

    # Create an array of hue values starting from 'initial_hue' and increasing
    # by 'delta_hue' for each pixel. The array length is initially set to be longer
    # than the number of pixels.
    hues = np.arange(initial_hue, initial_hue + len(pixels) * delta_hue, delta_hue)

    # ensure each pixel has a corresponding hue value.
    hues = hues[: len(pixels)]

    return hsv_to_rgb(hues, sat, val)


@lru_cache(maxsize=1024)
def _gaussian_kernel1d(sigma: float, order: int, array_len: int) -> NDArray:
    """
    Produces a 1D Gaussian or Gaussian-derivative filter kernel as a numpy array.

    Args:
        sigma (float): The standard deviation of the filter.
        order (int): The derivative-order to use. 0 indicates a Gaussian function, 1 a 1st order derivative, etc.
        radius (int): The kernel produced will be of length (2*radius+1)

    Returns:
        Array of length (2*radius+1) containing the filter kernel.
    """

    # Choose a radius for the filter kernel large enough to include all significant elements. Using
    # a radius of 4 standard deviations (rounded to int) will only truncate tail values that are of
    # the order of 1e-5 or smaller. For very small sigma values, just use a minimal radius.
    # trapping very small values of sigma to arbitarily 0.00001 to preven div zero crash
    sigma = max(0.00001, sigma)
    radius = max(1, round(4.0 * sigma))
    radius = min(int((array_len - 1) / 2), radius)
    radius = max(radius, 1)

    if order < 0:
        raise ValueError("Order must non-negative")
    if not (isinstance(radius, int) or radius.is_integer()) or radius <= 0:
        raise ValueError("Radius must a positive integer")

    p = Polynomial([0, 0, -0.5 / (sigma * sigma)])
    x = np.arange(-radius, radius + 1)
    phi_x = np.exp(p(x), dtype=np.double)
    phi_x /= phi_x.sum()

    if order > 0:
        # For Gaussian-derivative filters, the function must be derived one or more times.
        q = Polynomial([1])
        p_deriv = p.deriv()
        for _ in range(order):
            # f(x) = q(x) * phi(x) = q(x) * exp(p(x))
            # f'(x) = (q'(x) + q(x) * p'(x)) * phi(x)
            q = q.deriv() + q * p_deriv
        phi_x *= q(x)

    return phi_x


def fast_blur_array(array: NDArray, sigma: float) -> NDArray:
    """
    Apply fast Gaussian blur to a 1-dimensional array.

    Args:
        array (numpy.ndarray): The input array to be blurred.
        sigma (float): The standard deviation of the Gaussian kernel.

    Returns:
        numpy.ndarray: The blurred array.

    Raises:
        ValueError: If the input array is empty.
    """
    if len(array) == 0:
        raise ValueError("Cannot smooth an empty array")
    kernel = _gaussian_kernel1d(sigma, 0, len(array))
    return np.convolve(array, kernel, mode="same")


def smooth_radius(sigma: float) -> int:
    """How far the blur of smooth reaches at most: 4 standard deviations. What is farther
    away would count for less than 1e-5."""
    return max(1, round(4.0 * sigma))


def smooth(x, sigma):
    """
    Smooths a 1D array via a Gaussian filter.

    Args:
        x (array of floats): The array to be smoothed.
        sigma (float): The standard deviation of the smoothing filter to use.

    Returns:
        Array of same length as x.
    """

    if len(x) == 0:
        raise ValueError("Cannot smooth an empty array")

    filter_kernel = _gaussian_kernel1d(sigma, 0, smooth_radius(sigma))

    # The filter kernel will be applied by convolution in 'valid' mode, which includes only the
    # parts of the convolution in which the two signals full overlap, i.e. where the shorter signal
    # is entirely contained within the longer signal, producing an output signal of length equal to
    # the difference in length between the two input signals, plus one. So the input signal must be
    # extended by mirroring the ends (to give realistic values for the first and last pixels after
    # smoothing) until len(x_mirrored) - len(w) + 1 = len(x). This requires adding (len(w)-1)/2
    # values to each end of the input. If len(x) < (len(w)-1)/2, then the mirroring will need to be
    # performed over multiple iterations, as the mirrors can only, at most, triple the length of x
    # each time they are applied.
    extended_input_len = len(x) + len(filter_kernel) - 1
    x_mirrored = x
    while len(x_mirrored) < extended_input_len:
        mirror_len = min(len(x_mirrored), (extended_input_len - len(x_mirrored)) // 2)
        x_mirrored = np.r_[
            x_mirrored[mirror_len - 1 :: -1],
            x_mirrored,
            x_mirrored[-1 : -(mirror_len + 1) : -1],
        ]

    # Convolve the extended input copy with the filter kernel to apply the filter.
    # Convolving in 'valid' mode clips includes only the parts of the convolution in which the two
    # signals full overlap, i.e. the shorter signal is entirely contained within the longer signal.
    # It produces an output of length equal to the difference in length between the two input
    # signals, plus one. So this relies on the assumption that len(s) - len(w) + 1 >= len(x).
    y = np.convolve(x_mirrored, filter_kernel, mode="valid")

    assert len(y) == len(x)

    return y


# How often a second an effect does what it does in each frame, at any frame rate. It is
# no rate of a light: the speeds of the effects were made for it, when lights drew 62
# frames a second.
USUAL_FRAME_RATE = 62

# How often a second an effect takes a step that it can only take whole
# (Effect.whole_steps): as often as most lights are drawn, or a frame would now and then
# take two, which shows as a jump. A step is a little longer than a usual frame:
# what it does for so many of them keeps its speed.
STEPS_A_SECOND = BEATS_A_SECOND
USUAL_FRAMES_IN_A_STEP = USUAL_FRAME_RATE / STEPS_A_SECOND

# The longest time that one frame moves an effect on: two frames of the slowest
# light. After a pause an effect goes on, and does not catch up.
LONGEST_STEP_SECONDS = 0.2


# Numbers each Effect created (Effect.instance_number). next() on a count is
# atomic, so effects created on any thread get distinct numbers.
_instance_numbers = itertools.count(1)


@dataclass(frozen=True)
class OutputFilters:
    """What Effect.get_pixels does to a copy of an effect's pixels."""

    flip: bool
    mirror: bool
    background: NDArray[np.float64] | None
    brightness: float | None
    blur: float

    def apply(self, pixels: NDArray[np.floating]) -> NDArray[np.floating]:
        # order="F": all LEDs of one color, then those of the next. Without it, numpy
        # goes from LED to LED, and starts anew for every three numbers.
        if self.flip:
            pixels = np.flipud(pixels)

        if self.mirror:
            # Both halves show the brighter one of every two LEDs, from the middle to
            # the ends: their mean would be darker, and one alone would flicker. Of an
            # odd number, the first LED is in the middle.
            half, odd = divmod(len(pixels), 2)
            mirrored = np.empty_like(pixels)
            mirrored[half : half + odd] = pixels[:odd]
            right = mirrored[half + odd :]
            np.maximum(pixels[odd::2], pixels[odd + 1 :: 2], out=right, order="F")
            np.positive(right[::-1], out=mirrored[:half], order="F")
            pixels = mirrored

        if self.background is not None:
            np.add(pixels, self.background, out=pixels, order="F")

        if self.brightness is not None and self.brightness != 1:
            np.multiply(
                pixels,
                self.brightness,
                out=pixels,
                casting="unsafe",
            )

        # If the configured blur is greater than 0 and pixel_count > 3, apply blur
        # The matrix math requires > 3 pixels to work properly
        # And blurring with a less than 3 pixels seems... redundant
        # TODO: Handle RGBW properly
        if self.blur != 0.0 and len(pixels) > 3:
            kernel = _gaussian_kernel1d(self.blur, 0, len(pixels))

            blur(pixels, kernel)
        return pixels


# Weak: a saved effect gets a new model with each change.
_DEFAULT_SETTINGS: WeakKeyDictionary[type[PluginConfig], Mapping[str, object]] = (
    WeakKeyDictionary()
)


def _default_settings(model: type[PluginConfig]) -> Mapping[str, object]:
    """Worked out once: a list of scenes asks for them thousands of times."""
    settings = _DEFAULT_SETTINGS.get(model)
    if settings is None:
        settings = _DEFAULT_SETTINGS[model] = model.model_validate({}).as_dict()
    return settings


# An effect that is mirrored from the start has the setting anew, with this type.
Mirror = Annotated[
    bool,
    InForms(
        help="Both halves of the light show the same thing, and what would start at "
        "one end starts in the middle."
    ),
]


@BaseRegistry.no_registration
class Effect(BaseRegistry):
    """
    Manages an effect
    """

    NAME = ""
    CATEGORY: ClassVar[str]  # every registered effect sets it
    # What it shows and what in the music it follows, in one sentence, with
    # FLASHING_NOTE after it where that fits, and other words that people search
    # for. Every effect type of LedFx sets both; one of an extension may not.
    SUMMARY: ClassVar[str | None] = None
    SEARCH_WORDS: ClassVar[tuple[str, ...]] = ()
    # over ride in effect children to hide existing keys from UI
    HIDDEN_KEYS: ClassVar[Sequence[str] | None] = None
    # extend in effect children
    ADVANCED_KEYS: ClassVar[list[str]] = ["diag"]
    # over ride in effect children to allow edit and show others
    PERMITTED_KEYS: ClassVar[Sequence[str] | None] = None
    USES_MELBANK_RANGE = False
    # Whether the effect draws on the virtual's rows, so is made for a matrix
    USES_ROWS = False
    # The effects that it can run itself (ledfx.effects.parts), by name, and what
    # people read of each
    PARTS: ClassVar[Mapping[str, InForms]] = {}
    # Those whose colors nobody sees: new colors for all lights leave them alone
    PARTS_WITHOUT_COLORS: ClassVar[tuple[str, ...]] = ()
    # Whether only another effect can run it, as a part, and no light itself
    ONLY_AS_PART: ClassVar[bool] = False
    # Whether new colors need no restart: it goes over to them itself
    CHANGES_COLORS_ITSELF = False
    _config = None
    _stored_config: PluginConfig
    _active = False
    _virtual: "Virtual | None" = None
    # It only runs: the virtual's stored effect is another one, or none.
    runs_unstored: bool = False
    # Whether the last render only kept the frame before, as each takes too long.
    left_out_a_frame: bool = False
    # Of PARTS, those for which somebody has said what is to be there, also nothing.
    chosen_places: Collection[str] = ()

    # Basic effect properties that can be applied to all effects
    class Config(PluginConfig):
        blur: Blur = Field(0.0, description="Amount to blur the effect", ge=0.0, le=10)
        flip: Annotated[
            bool,
            InForms(
                title="Turn around",
                help="The effect starts at the other end of the light.",
            ),
        ] = Field(False, description="Flip the effect")
        mirror: Mirror = Field(False, description="Mirror the effect")
        brightness: Annotated[
            CoercedFloat,
            InForms(
                help="At 50%, everything the effect shows is half as bright.",
                percent_of=1,
            ),
        ] = Field(1.0, description="Brightness of strip", ge=0.0, le=1.0)
        background_color: BackgroundColor = Field(
            "#000000", description="Apply a background color"
        )
        background_brightness: Annotated[
            CoercedFloat,
            InForms(
                help="How bright the background color is. It has no effect while that "
                "color is black.",
                percent_of=1,
            ),
        ] = Field(1.0, description="Brightness of the background color", ge=0.0, le=1.0)
        diag: Annotated[
            bool,
            InForms(
                title="Show the frame rate",
                help="And how long LedFx takes to draw. It also writes them to its log.",
            ),
        ] = Field(False, description="Enable diagnostic logging")
        advanced: Annotated[
            bool | None,
            InForms(
                help="LedFx itself doesn't use this. A page can store here whether it "
                "shows the advanced settings."
            ),
        ] = Field(
            None,
            json_schema_extra={X_OMIT_DEFAULT: True, X_LEGACY: {"description": False}},
        )

    config = TypedConfig(Config)

    @property
    def stored_config(self) -> PluginConfig:
        """config as it is stored: a color or gradient may be the id of a
        palette entry, where config has its value. Whoever stores or copies the
        effect takes this; whoever draws, compares or answers v1 takes config."""
        return self._stored_config

    @property
    def parts(self) -> "Mapping[str, Effect]":
        """The effects that it runs itself, by their names in PARTS."""
        return {}

    def with_parts(self) -> "Iterator[tuple[str | None, Effect]]":
        """Itself, under None, and each of its parts under its name."""
        yield None, self
        yield from self.parts.items()

    def joins_change_of_all(self, setting: str, *, automatic: bool) -> bool:
        """Whether a change of every effect at once is for this setting of it too.
        automatic: for the colors of a cover, which leave those alone that are to keep
        their own."""
        return not (automatic and keeps_its_colors(self.config))

    def to_store(self) -> EffectEntry:
        """It and its parts, with their settings as they are stored."""
        return EffectEntry(
            type=self.type,
            config=self.stored_config.as_dict(),
            parts={
                name: EffectPart(type=part.type, config=part.stored_config.as_dict())
                for name, part in self.parts.items()
            },
        )

    def uses_palette_entry(self, palette_id: str) -> bool:
        """Whether it draws the saved color or gradient with this id."""
        return palette_id in self._stored_config.as_dict().values()

    def __init__(self, ledfx, config):
        # Unlike id, which the registry hands out again once this effect is
        # gone, this number is never reused while LedFx runs.
        self.instance_number = next(_instance_numbers)
        self._ledfx = ledfx
        self._config = None
        self.lock = threading.Lock()
        self.logsec = LogSecHelper(self)
        self._frame_memory = FrameMemory()
        self.passed = 0.0
        # At 60 and at 120 frames a second a quarter or three quarters of a step are then
        # over after each: a frame a few ms early or late does as many as the others.
        self._steps_due = 0.25
        # When the frame of the last whole steps was due.
        self._stepped_at: float | None = None
        self._last_frame_time = timeit.default_timer()
        self.now = self._last_frame_time
        self.background_mode = "additive"
        self.update_config(config)

    def __del__(self):
        if self._active:
            self._deactivate()

    def follow_audio(self, audio: "AudioAnalysisSource") -> None:
        """Take what a setting shared by many effects needs of this block of
        audio. An audio reactive effect calls it before its own
        audio_data_updated, with the effect's lock held."""

    def activate(self, virtual):
        """Attaches an output channel to the effect"""
        with self.lock:
            self._virtual = virtual
            self._last_frame_time = timeit.default_timer()
            self._stepped_at = None
            self.pixels = np.zeros((virtual.effective_pixel_count, 3))
            # Iterate all the base classes and check to see if the base
            # class has an on_activate method. If so, call it
            valid_classes = list(type(self).__bases__)
            valid_classes.append(type(self))
            for base in valid_classes:
                if hasattr(base, "on_activate"):
                    base.on_activate(self, virtual.effective_pixel_count)
            # deactivate() detached the diagnostics helper and turned it off:
            # attach it again, on or off as configured.
            self.logsec.effect = self
            self.logsec.diag = self.config.diag
            self._active = True
            _LOGGER.info("Effect %s activated.", self.NAME)

    def _deactivate(self):
        # we need this wrapper to ensure the full chain of
        # deactivation is protected
        with self.lock:
            self.deactivate()

    def deactivate(self):
        """Detaches an output channel from the effect"""
        self.pixels = None
        self._virtual = None  # Clear circular reference to allow garbage collection
        # Clear LogSecHelper reference to this effect
        if self.logsec:
            self.logsec.effect = None
            self.logsec.diag = False
        self._active = False
        _LOGGER.info("Effect %s deactivated.", self.NAME)

    @classmethod
    def get_combined_default_schema(cls) -> dict[str, object]:
        return dict(_default_settings(cls.config_model()))

    def update_config(
        self, config, timeout: float = -1, *, is_told: bool = True
    ) -> bool:
        """Change some settings; the others stay. False, and nothing is changed, if
        the effect's lock isn't free within timeout seconds, as a frame that hangs
        holds it. Without a timeout it waits for as long as that takes. is_told:
        whether it is an effect of the light itself, so that who follows the light
        hears of it."""
        if isinstance(config, PluginConfig):
            config = config.as_dict()  # effects are created from a validated model
        sent = sorted(config)
        if not self.lock.acquire(timeout=timeout):
            return False
        try:
            if self._config is not None:
                config = self._stored_config.as_dict() | config
            validated_config = type(self).config_model().model_validate(config)

            # A failing config_updated hook restores this, derived state included.
            old_state, old_diag = dict(vars(self)), self.logsec.diag
            self._stored_config = validated_config
            self._config = (
                self._ledfx.palette.drawn(validated_config)
                if palette_ids_in(validated_config)
                else validated_config
            )

            bg_color = parse_color(self.config.background_color)
            # if bg color is black then flag we don't need to run at render time
            self.bg_color_use = bg_color != parse_color(LEDFX_COLORS["black"])

            # calculate colors always as they are used sometimes anyway
            self._bg_color = np.array(bg_color) * self.config.background_brightness
            self._bg_color_pil = tuple(
                int(c * self.config.background_brightness) for c in bg_color
            )

            self.flip = self.config.flip
            self.mirror = self.config.mirror
            self.brightness = self.config.brightness
            self.logsec.diag = self.config.diag

            try:
                self.config_updated(self._config)
            except Exception:
                vars(self).update(old_state)
                self.logsec.diag = old_diag
                raise
            self._go_on_from(old_state)

            # Not the values: the address of an image can hold a login or token.
            _LOGGER.debug("Effect %s: changed %s", self.NAME, sent)

            if self._virtual and is_told:
                self._ledfx.events.fire_event(
                    EffectUpdatedEvent(self.id, self._virtual.id)
                )
        finally:
            self.lock.release()
        return True

    def _go_on_from(self, before: Mapping[str, object]) -> None:
        """config_updated has run. before: what each attribute was."""

    def config_updated(self, config):
        """
        Optional event for when an effect's config is updated. This
        should be used by the subclass only if they need to build up
        complex properties off the configuration, otherwise the config
        should just be referenced in the effect's loop directly.

        It runs at every step of a slider that somebody drags, so what the effect
        has come to, such as its place or its power, is set elsewhere: in __init__,
        on_activate or the class.

        An override passes config on with super().config_updated(config), first
        of all: its base classes prepare what they need too.
        """

    def _render(self):
        with self.lock:
            # its possible we were waiting on the effect being deactivated
            if self._active:
                self.log_sec()
                self.render()
                self.try_log()

    def render(self):
        """
        To be implemented by child effect
        Must act on self.pixels, setting the values of it
        The effect can use self.pixels to see the previous effect
        frame if it wants to use it for something
        """

    def get_pixels(self):
        """
        Get the current pixels for the effect and apply flip, mirror, blur, brightness and background color transformations

        Returns:
            numpy.ndarray: The modified pixel array.
        """
        with self.lock:
            if not hasattr(self, "pixels") or self.pixels is None:
                return None
            pixels = self._frame_memory.copy_of(self.pixels)
            # Taken with the copy: a config change after it is for the next frame.
            filters = OutputFilters(
                flip=self.flip,
                mirror=self.mirror,
                background=self._bg_color
                if self.bg_color_use and self.background_mode == "additive"
                else None,
                brightness=self.brightness,
                blur=self.config.blur,
            )
        # Outside the lock, so that the audio thread need not wait for it.
        return filters.apply(pixels)

    @property
    def is_active(self):
        """Return if the effect is currently active"""
        return self._active

    @property
    def own_draws(self) -> "Sequence[Drawn]":
        """What the drawing thread draws for the effect itself, beside the frames
        of its light: the steps of a time-based one."""
        return ()

    @property
    def pixel_count(self):
        """Returns the number of pixels for the channel"""
        return len(self.pixels)

    @property
    def name(self):
        return self.NAME

    @property
    def steps_passed(self) -> float:
        """How many of its usual frames the effect moves on by in this one: 1 at
        the default frame rate, about 2 at half of it. Multiply what moves per
        frame by it, and see still_there for what fades."""
        return self.passed * USUAL_FRAME_RATE

    def still_there(self, after_one_frame: float) -> float:
        """How much is left in this frame of something that fades, when
        after_one_frame (0 to 1) of it is left after each usual frame."""
        return after_one_frame**self.steps_passed

    def whole_steps(self, at_most: float = math.inf) -> int:
        """How many steps an effect does in this frame that can only do whole ones,
        such as a simulation tuned per frame: STEPS_A_SECOND, each for
        USUAL_FRAMES_IN_A_STEP. What is over counts in the next frame. Call it once a
        frame.

        at_most is how many steps the time since the last frame counts for at
        most, for an effect whose steps are too dear to make up for all of it."""
        frame_at = None if self._virtual is None else self._virtual.frame_at
        last, self._stepped_at = self._stepped_at, frame_at
        passed = self.passed
        if frame_at is not None and last is not None:
            # By the time at which it is drawn, a frame that is a little early or late
            # would now and then do one step less or more than the others.
            passed = min(frame_at - last, LONGEST_STEP_SECONDS)
        self._steps_due += min(passed * STEPS_A_SECOND, at_most)
        whole = int(self._steps_due)
        self._steps_due -= whole
        return whole

    def log_sec(self):
        self.now = timeit.default_timer()
        self.passed = min(self.now - self._last_frame_time, LONGEST_STEP_SECONDS)
        self._last_frame_time = self.now
        self.logsec.log_sec(self.now)

    def try_log(self):
        return self.logsec.try_log()


def settings_without_virtual(
    model: type[PluginConfig], settings: Mapping[str, object], virtual_id: str
) -> dict[str, object]:
    """What to change in an effect's settings so that none names virtual_id:
    each setting that does, with its default. Empty when none does."""
    return {
        name: model.model_fields[name].get_default()
        for name in fields_from_source(model, "virtuals")
        if settings.get(name) == virtual_id
    }


def without_missing_virtuals(
    config: PluginConfig, virtual_ids: Collection[str]
) -> PluginConfig:
    """An effect's config, with each setting that names a virtual other than
    virtual_ids (those there are) back at its default."""
    model = type(config)
    settings = config.as_dict()
    defaults = {
        name: model.model_fields[name].get_default()
        for name in fields_from_source(model, "virtuals")
        if settings.get(name) and settings[name] not in virtual_ids
    }
    return config.with_values(**defaults) if defaults else config


def keeps_its_colors(settings: PluginConfig) -> bool:
    """Whether somebody chose where an effect with these settings has its colors from."""
    return getattr(settings, "gradient_source", "auto") != "auto"


# An effect stores in "advanced" whether the UI showed its advanced settings.
_UI_STATE_KEYS = ("advanced",)


def hidden_settings(effect: type[Effect]) -> list[str]:
    """Those that forms don't offer, such as one that does nothing for this effect."""
    in_model = [
        k for k, shown in in_forms(effect.config_model()).items() if shown.hidden
    ]
    return list(
        dict.fromkeys((*(effect.HIDDEN_KEYS or ()), *in_model, *_UI_STATE_KEYS))
    )


def is_usable_as_layer(effect: type[Effect]) -> bool:
    """Whether an effect that people build can have this one of LedFx as a layer. Not one
    that runs others itself, nor one that names a light: a built effect runs on any, so
    that one could end up showing itself."""
    names_a_light = fields_from_source(effect.config_model(), "virtuals")
    return not (effect.PARTS or effect.ONLY_AS_PART or names_a_light)


class EffectRegistry(RegistryLoader[Effect]):
    """Thin wrapper around the effect registry that manages effects"""

    PACKAGE_NAME = "ledfx.effects"

    def __init__(self, ledfx):
        super().__init__(ledfx=ledfx, cls=Effect, package=self.PACKAGE_NAME)
        # The effects that people saved (ledfx.saved_effects). types() and
        # classes() leave them out: those are the same for every LedFx.
        self._saved_types: dict[str, type[SavedEffect]] = {}

    def add_type(self, type_id: str, effect: "type[SavedEffect]") -> None:
        """Let lights run a saved effect."""
        self._saved_types[type_id] = effect

    def remove_type(self, type_id: str) -> None:
        self._saved_types.pop(type_id, None)

    def saved_types(self) -> "Mapping[str, type[SavedEffect]]":
        """The class of each saved effect that can run, by its id."""
        return self._saved_types

    def saved_type(self, type_id: str) -> "type[SavedEffect] | None":
        """The class of a saved effect that can run. None for any other type."""
        return self._saved_types.get(type_id)

    def fitting(
        self, type_id: str, settings: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Stored settings as the type takes them now, with every default. Only
        a saved effect can have changed since they were stored: those of any
        other type stay as they are."""
        if type_id not in self._saved_types:
            return settings
        try:
            return self.validate_config(type_id, settings).as_dict()
        except ValidationError:  # a bad common setting: refused when it starts
            return settings

    @override
    def types(self) -> list[str]:
        """Those that lights can run."""
        return list(self.classes())

    @override
    def classes(self) -> dict[str, type[Effect]]:
        """Those that lights can run."""
        return {
            type_id: effect
            for type_id, effect in super().classes().items()
            if not effect.ONLY_AS_PART
        }

    @override
    def knows(self, type: str) -> bool:
        return type in self._saved_types or super().knows(type)

    def lights_can_run(self, type_id: str) -> bool:
        return self.knows(type_id) and not self.get_class(type_id).ONLY_AS_PART

    def ensure_lights_can_run(
        self, type_id: str, *, at: tuple[str | int, ...] = ("body",)
    ) -> None:
        """Invalid, at the type of what the request has at at, for a type that no
        light can run."""
        if not self.knows(type_id):
            raise Invalid(unknown_type("effect", type_id), loc=(*at, "type"))
        if not self.lights_can_run(type_id):
            raise Invalid(
                Message(
                    "effect_only_as_part",
                    "The effect {effect} can only be a part of another effect",
                    effect=self.get_class(type_id).NAME,
                ),
                loc=(*at, "type"),
            )

    @override
    def get_class(self, type: str) -> type[Effect]:
        """Raises KeyError for an unknown type."""
        return self._saved_types.get(type) or super().get_class(type)

    def validate_config(
        self, type_id: str, settings: Mapping[str, object]
    ) -> PluginConfig:
        """The effect type's own config for these settings, validated by its
        model; settings left out take their defaults. Every conversion from
        raw settings to an effect's config goes through here. Raises
        ValidationError for a bad value and KeyError for an unknown type."""
        return self.get_class(type_id).config_model().model_validate(settings)

    def checked_parts(
        self, type_id: str, parts: Mapping[str, EffectPart]
    ) -> dict[str, EffectPart]:
        """parts for an effect of a registered type, each with every setting. Raises
        Invalid for one that it can't have, and for a setting that is refused."""
        return {
            name: self.checked_part(type_id, name, part, at=("body", "parts", name))
            for name, part in parts.items()
        }

    def is_usable_part(self, type_id: str, name: str, part: EffectPart) -> bool:
        """Whether an effect of a registered type can run this stored part."""
        try:
            self.checked_part(type_id, name, part)
        except Invalid:
            return False
        return True

    def usable_parts(
        self, type_id: str, parts: Mapping[str, EffectPart]
    ) -> dict[str, EffectPart]:
        """checked_parts, for some that were stored a while ago: without those that
        can't be used now."""
        usable: dict[str, EffectPart] = {}
        for name, part in parts.items():
            try:
                usable[name] = self.checked_part(type_id, name, part)
            except Invalid as err:
                _LOGGER.warning("The %s of %s is left out: %s", name, type_id, err)
        return usable

    def checked_part(
        self,
        type_id: str,
        name: str,
        part: EffectPart,
        *,
        at: tuple[str | int, ...] = ("body",),
    ) -> EffectPart:
        """checked_parts for one of them, which the request has at at."""
        owner = self.get_class(type_id)
        if name not in owner.PARTS:
            raise Invalid(
                Message(
                    "effect_has_no_such_part",
                    'The effect {effect} has no part "{part}"',
                    effect=owner.NAME,
                    part=name,
                ),
                loc=at,
            )
        if not self.knows(part.type):
            raise Invalid(unknown_type("effect", part.type), loc=(*at, "type"))
        effect = self.get_class(part.type)
        if effect.PARTS:
            raise Invalid(
                Message(
                    "effect_not_usable_as_part",
                    "The effect {effect} can't be a part of another effect",
                    effect=effect.NAME,
                ),
                loc=(*at, "type"),
            )
        try:
            config = self.validate_config(part.type, part.config)
        except ValidationError as err:
            first = err.errors()[0]
            raise Invalid(
                told_by(first),
                loc=(*at, "config", *first["loc"]),
                with_ids=first["msg"],
            ) from err
        return EffectPart(type=part.type, config=config.as_dict())

    def ensure_usable_as_layer(self, type_id: str) -> None:
        """Invalid for a type that is unknown, or can't be a layer of a built effect."""
        if not self.knows(type_id):
            raise Invalid(unknown_type("effect", type_id))
        effect = self.get_class(type_id)
        if type_id in self._saved_types or not is_usable_as_layer(effect):
            raise Invalid(
                Message(
                    "effect_not_usable_as_layer",
                    "The effect {effect} can't be a layer of another effect",
                    effect=effect.NAME,
                )
            )

    def settings_of_layer(
        self, type_id: str, settings: Mapping[str, object]
    ) -> PluginConfig:
        """The settings of an effect of LedFx that a built one shows as a layer. Raises
        as ensure_usable_as_layer does, and ValidationError for a bad setting."""
        self.ensure_usable_as_layer(type_id)
        return self.validate_config(type_id, settings)

    def hidden_settings_of(self, type_id: str) -> list[str]:
        """hidden_settings of an effect that there is."""
        return hidden_settings(self.get_class(type_id))

    def new_part(self, part: EffectPart) -> Effect:
        """A new effect for a part. It isn't listed here as others are: it goes with
        the effect that has it. Raises ValidationError for a bad setting."""
        effect_class = self.get_class(part.type)
        effect = effect_class(self._ledfx, self.validate_config(part.type, part.config))
        effect.identify(part.type, part.type)
        return effect

    def validate_plain_config(
        self, type_id: str, settings: Mapping[str, object]
    ) -> PluginConfig:
        """validate_config for an API v1 client, which knows no palette ids: a
        color or gradient must be a value."""
        model = self.get_class(type_id).config_model()
        return model.model_validate(settings, context=PLAIN_COLORS_ONLY)

    def stored_settings_without_virtual(
        self, type_id: str, settings: Mapping[str, object], virtual_id: str
    ) -> dict[str, object]:
        """settings_without_virtual for stored settings. Empty for a type
        that is not registered: which settings name a virtual is unknown."""
        if not self.knows(type_id):
            return {}
        model = self.get_class(type_id).config_model()
        return settings_without_virtual(model, settings, virtual_id)
