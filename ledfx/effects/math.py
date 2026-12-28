import time
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray


@lru_cache(maxsize=64)
def _normalized_linspace(size):
    return np.linspace(0, 1, size)


def mod_1(
    values: NDArray[np.floating], out: NDArray[np.floating] | None = None
) -> NDArray[np.floating]:
    """np.mod(values, 1), the same to the last bit but much faster: numpy divides one
    value after the other, and rounds and subtracts several at once."""
    return np.subtract(values, np.floor(values), out=out)


def interpolate_pixels(pixels, new_length):
    """Resizes a pixel array by linearly interpolating the values"""
    if len(pixels) == new_length:
        return pixels

    x_old = _normalized_linspace(len(pixels))
    x_new = _normalized_linspace(new_length)
    new_pixels = np.zeros((len(x_new), pixels.shape[1]))

    # Interpolate the R,G,B portions of the pixel array
    # Lots of attempts at vectorisation/performance improvements here
    # This appears to be optimal from a readability/performance point of view
    # TODO: If we ever move to RGBW pixel arrays, uncomment the last line to operate on the W portion

    new_pixels[:, 0] = np.interp(x_new, x_old, pixels[:, 0])  # R
    new_pixels[:, 1] = np.interp(x_new, x_old, pixels[:, 1])  # G
    new_pixels[:, 2] = np.interp(x_new, x_old, pixels[:, 2])  # B
    # new_pixels[:, 3] = np.interp(x_new, x_old, pixels[:, 3]) # W
    return new_pixels


def volume_of_parts(
    heard: NDArray[np.floating], parts: int, *, loudest: bool
) -> NDArray[np.floating]:
    """The mean, or the loudest, of each of the parts that np.array_split() would
    divide heard into. Some of them are one longer than the others, so two calls do
    for all. One for each part takes longer than adding up its values."""
    length, longer = divmod(len(heard), parts)
    where = longer * (length + 1)
    of_each_length = (
        heard[:where].reshape(longer, length + 1),
        heard[where:].reshape(parts - longer, length),
    )
    return np.concatenate(
        [same.max(axis=1) if loudest else same.mean(axis=1) for same in of_each_length]
    )


def triangle(values: NDArray[np.floating]) -> NDArray[np.floating]:
    """0 at whole numbers, 1 halfway between them, and straight lines from one to the
    other. It looks much like a sine wave.

    It stays just below 1, as hues start again there: an LED at the top would get the
    first color of the gradient, and those beside it the last. Give it float64: in
    float32, what is just below 1 is 1."""
    from_the_middle = np.abs(values - np.floor(values) - 0.5)
    return 1 - 2 * np.maximum(from_the_middle, 1e-16)


class ExpFilter:
    """Simple exponential smoothing filter

    alpha_rise and alpha_decay are how far one update moves the value towards a
    higher and a lower one: 0 not at all, 1 all the way."""

    def __init__(self, val=None, alpha_decay=0.5, alpha_rise=0.5):
        assert 0.0 < alpha_decay < 1.0, "Invalid decay smoothing factor"
        assert 0.0 < alpha_rise < 1.0, "Invalid rise smoothing factor"
        self.alpha_decay = alpha_decay
        self.alpha_rise = alpha_rise
        self.value = val

    def update(self, value, times: float = 1):
        """Smooth towards value, as this many updates with it would. An effect
        that updates a filter in each frame passes its steps_passed, so that the
        filter takes as long at any frame rate."""
        # Handle deferred initilization
        if self.value is None:
            self.value = value
            return self.value

        alpha_rise, alpha_decay = self.alpha_rise, self.alpha_decay
        if times != 1:
            alpha_rise = 1.0 - (1.0 - alpha_rise) ** times
            alpha_decay = 1.0 - (1.0 - alpha_decay) ** times

        if isinstance(self.value, (list, np.ndarray, tuple)):
            alpha = value - self.value
            alpha[alpha > 0.0] = alpha_rise
            alpha[alpha <= 0.0] = alpha_decay
        else:
            alpha = alpha_rise if value > self.value else alpha_decay

        self.value = alpha * value + (1.0 - alpha) * self.value

        return self.value


class CalibratorPatternCache:
    """
    Manages cached calibration patterns for efficient rendering.

    The pattern consists of 4 phases:
    1. Full brightness
    2. Fade to dim (20%)
    3. Dim brightness
    4. Fade to full

    Patterns are pre-computed and cached, then animated by rolling.
    Pre-parses calibration colors to avoid repeated parsing overhead.
    """

    # Pre-parsed calibration colors (RGBCMY) as numpy arrays
    _CALIBRATION_COLORS = None
    _BLACK_COLOR = None
    _WHITE_COLOR = None

    def __init__(self, animation_period=3.0, dim_factor=0.2):
        """
        Args:
            animation_period: Time in seconds for one complete animation cycle
            dim_factor: Brightness multiplier for dim phase (0.0-1.0)
        """
        self.animation_period = animation_period
        self.dim_factor = dim_factor
        self._time_offset = time.perf_counter()  # For animation timing
        self._color_index = 0  # For cycling through colors

        # Initialize pre-parsed colors on first instantiation
        if CalibratorPatternCache._CALIBRATION_COLORS is None:
            from ledfx.color import parse_color

            color_names = [
                "red",
                "green",
                "blue",
                "cyan",
                "magenta",
                "#ffff00",
            ]
            CalibratorPatternCache._CALIBRATION_COLORS = [
                np.array(parse_color(name), dtype=float) for name in color_names
            ]
            CalibratorPatternCache._BLACK_COLOR = np.array([0.0, 0.0, 0.0], dtype=float)
            CalibratorPatternCache._WHITE_COLOR = np.array(
                parse_color("white"), dtype=float
            )

    def get_next_color(self):
        """
        Get the next color in the calibration sequence (RGBCMY).

        Returns:
            np.ndarray: RGB color array
        """
        color = self._CALIBRATION_COLORS[self._color_index]
        self._color_index = (self._color_index + 1) % len(self._CALIBRATION_COLORS)
        return color

    def reset_color_sequence(self):
        """Reset color sequence to start from red."""
        self._color_index = 0

    @property
    def black_color(self):
        """Get cached black color array."""
        return self._BLACK_COLOR

    @property
    def white_color(self):
        """Get cached white color array."""
        return self._WHITE_COLOR

    @staticmethod
    @lru_cache(maxsize=32)
    def _create_base_pattern(length, dim_factor):
        """
        Creates a base calibration pattern for a given length.

        This is cached based on length and dim_factor.
        Uses efficient numpy operations to create the entire pattern at once.

        Args:
            length: Number of pixels in the pattern
            dim_factor: Brightness multiplier for dim phase

        Returns:
            np.ndarray: Shape (length, 1) with brightness values 0.0-1.0
        """
        # Create brightness envelope for entire pattern using vectorized operations
        # This is much faster than creating 4 separate interpolations and vstacking
        indices = np.arange(length)

        # Determine which phase each pixel is in
        phase = (indices / length) * 4.0  # 0-4 range

        # Calculate brightness for each pixel based on phase
        brightness = np.ones(length)

        # Phase 0: [0.0, 1.0) - Full brightness (1.0)
        # Phase 1: [1.0, 2.0) - Fade from 1.0 to dim_factor
        # Phase 2: [2.0, 3.0) - Dim brightness (dim_factor)
        # Phase 3: [3.0, 4.0) - Fade from dim_factor to 1.0

        # Vectorized brightness calculation
        mask_phase1 = (phase >= 1.0) & (phase < 2.0)
        mask_phase2 = (phase >= 2.0) & (phase < 3.0)
        mask_phase3 = (phase >= 3.0) & (phase < 4.0)

        brightness[mask_phase1] = 1.0 - (phase[mask_phase1] - 1.0) * (1.0 - dim_factor)
        brightness[mask_phase2] = dim_factor
        brightness[mask_phase3] = dim_factor + (phase[mask_phase3] - 3.0) * (
            1.0 - dim_factor
        )

        # Return as (length, 1) array for broadcasting with color
        return brightness[:, np.newaxis]

    def get_pattern(self, color, length, step):
        """
        Get an animated calibration pattern for the current time.

        Args:
            color: RGB color as numpy array [R, G, B] with values 0.0-255.0
            length: Number of pixels in the pattern
            step: Direction multiplier (+1 or -1 for forward/reverse)

        Returns:
            np.ndarray: Shape (length, 3) with RGB values
        """
        # Get or create cached base pattern
        base_pattern = self._create_base_pattern(length, self.dim_factor)

        # Apply color (broadcasting: (length, 1) * (3,) -> (length, 3))
        pattern = base_pattern * color

        # Calculate roll amount based on current time
        time_fraction = (
            (time.perf_counter() - self._time_offset) % self.animation_period
        ) / self.animation_period
        shift_amount = int(length * time_fraction * step)

        # Roll the pattern
        if shift_amount != 0:
            pattern = np.roll(pattern, shift_amount, axis=0)

        return pattern

    def get_pattern_batch(self, segments_data, current_time=None):
        """
        Generate patterns for multiple segments efficiently.

        This allows sharing the time calculation across all segments.

        Args:
            segments_data: List of (color, length, step) tuples
            current_time: Optional pre-calculated time (avoids timer call)

        Returns:
            List of pattern arrays
        """
        if current_time is None:
            current_time = time.perf_counter()

        time_fraction = (
            (current_time - self._time_offset) % self.animation_period
        ) / self.animation_period

        patterns = []
        for color, length, step in segments_data:
            base_pattern = self._create_base_pattern(length, self.dim_factor)
            pattern = base_pattern * color

            shift_amount = int(length * time_fraction * step)
            if shift_amount != 0:
                pattern = np.roll(pattern, shift_amount, axis=0)

            patterns.append(pattern)

        return patterns
