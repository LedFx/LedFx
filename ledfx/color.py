import itertools
import logging
from collections import namedtuple
from collections.abc import Collection, Mapping
from functools import lru_cache
from typing import TypedDict

import numpy as np
from numpy.typing import NDArray
from PIL import ImageColor

from ledfx.fsutil import escape_half_an_emoji
from ledfx.messages import BadValue, Message

_LOGGER = logging.getLogger(__name__)
RGB = namedtuple("RGB", ("red", "green", "blue"))


class Gradient:
    """
    Represents a gradient with a list of colors and a mode.

    Attributes:
        colors (list): A list of tuples representing colors and their positions in the gradient.
        mode (str): The mode of the gradient (e.g., "linear", "radial").
        angle (str): The angle of the gradient (e.g., "90deg").

    Methods:
        from_string(cls, gradient_str: str) -> Gradient: Parses a gradient from a string.
    """

    __slots__ = "angle", "colors", "mode"

    @classmethod
    def from_string(cls, gradient_str: str):
        """
        Parses a gradient from a string of the format:
        "linear-gradient(90deg, rgb(100, 0, 255) 0%, #800000 50%, #ec77ab 100%)"
        or
        "mode(angle, *colors)"
        where each color is associated with a % value for its position in the gradient.

        Args:
            gradient_str (str): The string representation of the gradient.

        Returns:
            Gradient: The parsed gradient object.
        """
        # If gradient is predefined, get the definition
        gradient_str = LEDFX_GRADIENTS.get(gradient_str, gradient_str)
        # Get mode
        mode, angle_colors = gradient_str.split("(", 1)
        mode.strip("-gradient")
        # Get angle
        angle, colors = angle_colors.strip(")").split(",", 1)
        angle = int(angle.strip("deg"))
        # Split each color/position string
        colors = colors.split("%")
        colors = [color.strip(", ").rsplit(" ", 1) for color in colors if color.strip()]
        # Parse color and position
        colors = [
            (parse_color(color), float(position) / 100.0) for color, position in colors
        ]
        # Sort color list by position (0.0->1.0)
        colors.sort(key=lambda tup: tup[1])

        return cls(colors, mode, angle)

    def __init__(self, colors, mode="linear", angle="90"):
        self.colors = colors
        self.mode = mode
        self.angle = angle

    def sample(self, position: float) -> str:
        """
        Return a hex color string sampled from this Gradient at a normalized
        position in [0.0, 1.0].
        """
        pos = max(0.0, min(1.0, float(position)))

        # Expecting self.colors as iterable of (RGB, pos) pairs
        stops = list(self.colors)
        # Ensure sorted by position
        stops.sort(key=lambda c: c[1])

        # Fast bounds
        first_color, first_pos = stops[0]
        last_color, last_pos = stops[-1]
        if pos <= first_pos:
            return (
                f"#{first_color.red:02x}{first_color.green:02x}{first_color.blue:02x}"
            )
        if pos >= last_pos:
            return f"#{last_color.red:02x}{last_color.green:02x}{last_color.blue:02x}"

        # Find containing segment and linearly interpolate
        for (c1, p1), (c2, p2) in itertools.pairwise(stops):
            if p1 <= pos <= p2:
                t = 0.0 if p2 == p1 else (pos - p1) / (p2 - p1)
                r = round(c1.red + (c2.red - c1.red) * t)
                g = round(c1.green + (c2.green - c1.green) * t)
                b = round(c1.blue + (c2.blue - c1.blue) * t)
                return f"#{r:02x}{g:02x}{b:02x}"

        # Fallback
        return "#000000"


def hsv_to_rgb(hue: NDArray, saturation: float, value: float) -> NDArray:
    """
    Converts an array of Hues using provided saturation and value properties to an RGB array.

    Args:
        hue (numpy.ndarray): Array of hue values (0 to 1).
        saturation (float between 0 and 1): The saturation ("brightness") of the color.
        value (float between 0 and 1): The value ("colorfulness") of the color.

    Returns:
        numpy.ndarray: An array of RGB values where each RGB value is in the range
                       0 to 255.

    """

    # The hue value is scaled by 6 to map it to one of the six sections of the
    # RGB color wheel.
    hue_i = hue * 6

    # The integer part of h_i determines the section of the color wheel the hue
    # belongs to.
    i = np.floor(hue_i).astype(int)

    # The fractional part of h_i.
    f = hue_i - i

    # Intermediate values for the RGB conversion process.
    p = value * (1 - saturation)
    q = value * (1 - saturation * f)
    t = value * (1 - saturation * (1 - f))

    # Ensure that i values are within the range [0, 5].
    i = i % 6

    # Preparing an array for RGB values.
    rgb = np.empty((hue.shape[0], 3))

    # Select the same sector values without broadcasting six alternatives per
    # channel through np.choose. This matters for large Rainbow pixel arrays;
    # keep the arithmetic above unchanged to preserve RGB rounding.
    rgb[:, 0] = np.where(
        (i == 0) | (i == 5), value, np.where(i == 1, q, np.where(i == 4, t, p))
    )
    rgb[:, 1] = np.where(
        (i == 1) | (i == 2), value, np.where(i == 3, q, np.where(i == 0, t, p))
    )
    rgb[:, 2] = np.where(
        (i == 3) | (i == 4), value, np.where(i == 5, q, np.where(i == 2, t, p))
    )

    # Scale the RGB values to the 0-255 range
    rgb *= 255
    return rgb


def hsv_to_rgb_vect(h, s, v, out=None):
    """
    h, s, v: float32 arrays (N,) in [0,1]
    Returns float32 RGB in [0,255]. If `out` (N,3) float32 is provided, writes in-place.
    """
    h = np.asarray(h, dtype=np.float32)
    s = np.asarray(s, dtype=np.float32)
    v = np.asarray(v, dtype=np.float32)

    N = h.shape[0]
    if out is None:
        out = np.empty((N, 3), dtype=np.float32)

    r = out[:, 0]
    g = out[:, 1]
    b = out[:, 2]

    h6 = (h * 6.0).astype(np.float32)
    i = np.floor(h6).astype(np.int32)  # sector 0..5
    f = h6 - i

    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))

    m0 = i == 0
    r[m0] = v[m0]
    g[m0] = t[m0]
    b[m0] = p[m0]
    m1 = i == 1
    r[m1] = q[m1]
    g[m1] = v[m1]
    b[m1] = p[m1]
    m2 = i == 2
    r[m2] = p[m2]
    g[m2] = v[m2]
    b[m2] = t[m2]
    m3 = i == 3
    r[m3] = p[m3]
    g[m3] = q[m3]
    b[m3] = v[m3]
    m4 = i == 4
    r[m4] = t[m4]
    g[m4] = p[m4]
    b[m4] = v[m4]
    m5 = i >= 5
    r[m5] = v[m5]
    g[m5] = p[m5]
    b[m5] = q[m5]

    out *= 255.0
    return out


def rgb_to_hsv_vect(rgb, out=None):
    """
    rgb: (N,3) or (3,) uint8/float; returns float32 HSV in [0,1].
    If `out` (N,3) float32 is provided, writes in-place.
    """
    arr = np.asarray(rgb, dtype=np.float32)
    scalar = arr.ndim == 1
    if scalar:
        arr = arr[np.newaxis, :]

    arr = arr / 255.0
    r, g, b = arr[:, 0], arr[:, 1], arr[:, 2]

    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc

    if out is None:
        out = np.empty((arr.shape[0], 3), dtype=np.float32)
    h = out[:, 0]
    s = out[:, 1]
    v = out[:, 2]

    v[:] = maxc

    s[:] = 0.0
    nz = maxc != 0.0
    s[nz] = delta[nz] / maxc[nz]

    h[:] = 0.0
    mask = delta > 0.0
    r_eq = (maxc == r) & mask
    g_eq = (maxc == g) & mask
    b_eq = (maxc == b) & mask

    h[r_eq] = ((g[r_eq] - b[r_eq]) / delta[r_eq]) % 6.0
    h[g_eq] = ((b[g_eq] - r[g_eq]) / delta[g_eq]) + 2.0
    h[b_eq] = ((r[b_eq] - g[b_eq]) / delta[b_eq]) + 4.0

    h[:] = (h / 6.0) % 1.0
    return out[0] if scalar else out


def not_a_color(value: object) -> BadValue:
    text = escape_half_an_emoji(str(value))
    return BadValue(Message("color_not_valid", "Invalid color: {value}", value=text))


def not_a_gradient(value: object) -> BadValue:
    text = escape_half_an_emoji(str(value))
    return BadValue(
        Message("gradient_not_valid", "Invalid gradient: {value}", value=text)
    )


def parse_color(color: str | list[int] | tuple[int, ...]) -> RGB:
    """
    Parses a color value and returns an RGB object.

    Args:
        color (str, list, tuple): The color value to be parsed. It can be a string representing a color name,
                                 a list/tuple representing RGB values, or a string representing a HEX color code.

    Returns:
        RGB: An RGB object representing the parsed color.

    Raises:
        ValueError: If the color value is invalid or cannot be parsed.

    """
    # A list or tuple is [r, g, b] (alpha removed): refuse a channel that is
    # not an int in 0..255 rather than format it into a malformed hex.
    if isinstance(color, (list, tuple)):
        if len(color) != 3 or not all(type(c) is int and 0 <= c <= 255 for c in color):
            raise BadValue(
                Message(
                    "color_channels_not_valid",
                    "color channels must be integers from 0 to 255, got {channels}",
                    channels=str(list(color)),
                )
            )
        return RGB(*color)
    # Otherwise, it needs to be a string to continue
    if not isinstance(color, str):
        raise not_a_color(color)
    return _parse_color_text(color)


# Every change of a setting reads all colors of the effect, and most are the same.
@lru_cache(maxsize=1024)
def _parse_color_text(color: str) -> RGB:
    try:
        # Try to find the color in the pre-defined dict
        if color in LEDFX_COLORS:
            color = LEDFX_COLORS[color]
        # Try to parse it as a HEX. The short form has one digit per channel,
        # which counts twice, as in CSS: #abc is #aabbcc.
        if color.startswith("#"):
            color = color.strip("#")
            digits = "".join(d + d for d in color) if len(color) == 3 else color
            return RGB(*int(digits, 16).to_bytes(3, "big"))
        # Failing that, try to parse it using ImageColor
        return RGB(*ImageColor.getrgb(color))
    # OverflowError: a hex value too long for three bytes (#1000000).
    except (ValueError, AssertionError, OverflowError):
        raise not_a_color(color)


def parse_gradient(gradient: str):
    """
    Parse a gradient string and return the corresponding gradient object.

    The gradient can be either a color or a full gradient. The function tries to parse
    the gradient using the `Gradient.from_string` and `parse_color` functions. If
    successful, it returns the parsed gradient object. If parsing fails, a warning
    is logged and a `ValueError` is raised.

    Args:
        gradient (str): The gradient string to parse.

    Returns:
        Gradient: The parsed gradient object.

    Raises:
        ValueError: If the gradient string is invalid.
    """
    for func in Gradient.from_string, parse_color:
        try:
            return func(gradient)
        except Exception:  # noqa: BLE001, S112
            continue
    refusal = not_a_gradient(gradient)
    _LOGGER.warning("%s", refusal)
    raise refusal


def validate_color(color: str) -> str:
    """
    Validates and formats a color.

    Args:
        color: A color name or hex string.

    Returns:
        str: The validated and formatted color string.

    """
    if isinstance(color, str):
        return coerce_color(color)
    raise not_a_color(color)


def coerce_color(value: object) -> str:
    """
    Formats a color given as a name, a hex string or an [r, g, b] list or
    tuple. This is the lenient form for config loading and v1; requests
    use validate_color, which takes only a string.

    Raises:
        ValueError: If value is not a color.
    """
    if isinstance(value, (str, list, tuple)):
        return "#{:02x}{:02x}{:02x}".format(*parse_color(value))
    raise not_a_color(value)


def get_color_at_position(gradient_like, position: float) -> str:
    """
    Accepts a Gradient instance, an inline gradient string, or a simple color
    string and returns a hex color sampled at `position` (0.0..1.0).
    """
    # If caller passed a Gradient instance, use it directly
    if isinstance(gradient_like, Gradient):
        return gradient_like.sample(position)

    # If it is a simple RGB value returned by parse_gradient, handle
    try:
        parsed = parse_gradient(gradient_like)
    except Exception:  # noqa: BLE001
        # If parse fails, assume it's a color string and validate
        return coerce_color(gradient_like)

    if isinstance(parsed, RGB):
        return "#{:02x}{:02x}{:02x}".format(*parsed)

    # Otherwise parsed is a Gradient
    return parsed.sample(position)


class GradientWithoutColors(ValueError):
    """It parses, but there is nothing to draw."""


def has_no_colors(gradient: str) -> bool:
    """Whether it is a gradient without color stops, so nothing to draw."""
    try:
        return not Gradient.from_string(gradient).colors
    except ValueError:
        return False  # a single color, or no gradient at all


def validate_gradient(gradient: str) -> str:
    """
    Validates a gradient that is to be drawn. A single color works too.

    Returns:
        str: gradient, unchanged.

    Raises:
        GradientWithoutColors: If gradient has no color stops.
        ValueError: If gradient is not a color or a gradient.
    """
    if not isinstance(gradient, str):
        raise not_a_gradient(gradient)
    _check_can_be_drawn(gradient)
    return gradient


# As with colors. An error isn't remembered, so a bad one is logged each time.
@lru_cache(maxsize=256)
def _check_can_be_drawn(gradient: str) -> None:
    parse_gradient(gradient)
    if has_no_colors(gradient):
        raise GradientWithoutColors(
            escape_half_an_emoji(f"Gradient has no colors: {gradient}")
        )


def resolve_gradient(
    value: str, gradients: Mapping[str, str]
) -> tuple[str, Gradient | RGB]:
    """The text to store for a gradient a user asked for, and the gradient.

    Args:
        value: the name of a gradient, or its CSS. A single color works too.
        gradients: the CSS of each saved and built-in gradient, by name.

    Raises:
        ValueError: if value is not a name, and does not parse.
    """
    asked_for = value.strip()
    text = gradients.get(asked_for, asked_for)
    return text, parse_gradient(text)


class ColorGroup(TypedDict):
    """Color settings that get the same color of a gradient."""

    # The position on the gradient (0.0-1.0), or None to leave them alone.
    value: float | None
    keys: list[str]


# Color group definitions for applying global color settings to effects.
COLOR_GROUPS: list[ColorGroup] = [
    {
        "value": 0.0,
        "keys": [
            "lows_color",
            "color_lows",
            "color_low",
            "low_band",
            "color_beat",
            "color_min",
            "color",
        ],
    },
    {
        "value": 0.5,
        "keys": [
            "color_mid",
            "color_mids",
            "mid_band",
            "mids_color",
            "hit_color",
            "color_scan",
            "color_bar",
            "text_color",
        ],
    },
    {
        "value": 1.0,
        "keys": [
            "color_high",
            "high_band",
            "high_color",
            "sparks_color",
            "strobe_color",
            "color_max",
        ],
    },
    {
        "value": None,
        "keys": [
            "flash_color",
            "pixel_color",
            "color_peak",
        ],
    },
]


def build_gradient_config(
    gradient_input: str,
    gradients: Mapping[str, str],
    skip_keys: Collection[str] = (),
) -> dict[str, str]:
    """The settings that give an effect a gradient, and the colors sampled
    from it.

    Args:
        gradient_input: the name of a gradient, or its CSS.
        gradients: the CSS of each saved and built-in gradient, by name.
        skip_keys: settings to leave out (e.g. those the caller gives itself).

    Raises:
        ValueError: if the gradient cannot be resolved.
    """
    text, gradient = resolve_gradient(gradient_input, gradients)
    changes = {"gradient": text}
    for group in COLOR_GROUPS:
        if group["value"] is None:
            continue
        try:
            color_at_pos = get_color_at_position(gradient, group["value"])
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Failed to sample gradient at %s: %s",
                group["value"],
                exc,
            )
            continue
        for color_key in group["keys"]:
            if color_key not in skip_keys:
                changes[color_key] = color_at_pos
    return changes


LEDFX_COLORS = {
    "red": "#ff0000",
    "orange-deep": "#ff2800",
    "orange": "#ff7800",
    "yellow": "#ffc800",
    "yellow-acid": "#a0ff00",
    "green": "#00ff00",
    "green-forest": "#228b22",
    "green-spring": "#00ff7f",
    "green-teal": "#008080",
    "green-turquoise": "#00c78c",
    "green-coral": "#00ff32",
    "cyan": "#00ffff",
    "blue": "#0000ff",
    "blue-light": "#4169e1",
    "blue-navy": "#000080",
    "blue-aqua": "#00ffff",
    "purple": "#800080",
    "pink": "#ff00b2",
    "magenta": "#ff00ff",
    "black": "#000000",
    "white": "#ffffff",
    "gold": "#ffd700",
    "hotpink": "#ff69b4",
    "lightblue": "#add8e6",
    "lightgreen": "#98fb98",
    "lightpink": "#ffb6c1",
    "lightyellow": "#ffffe0",
    "maroon": "#800000",
    "mint": "#bdfcc9",
    "olive": "#556b2f",
    "peach": "#ff6464",
    "plum": "#dda0dd",
    "sepia": "#5e2612",
    "skyblue": "#87ceeb",
    "steelblue": "#4682b4",
    "tan": "#d2b48c",
    "violetred": "#d02090",
}

LEDFX_GRADIENTS = {
    "Rainbow": "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(255, 120, 0) 14%, rgb(255, 200, 0) 28%, rgb(0, 255, 0) 42%, rgb(0, 199, 140) 56%, rgb(0, 0, 255) 70%, rgb(128, 0, 128) 84%, rgb(255, 0, 178) 98%)",
    "Dancefloor": "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(255, 0, 178) 50%, rgb(0, 0, 255) 100%)",
    "Plasma": "linear-gradient(90deg, rgb(0, 0, 255) 0%, rgb(128, 0, 128) 25%, rgb(255, 0, 0) 50%, rgb(255, 40, 0) 75%, rgb(255, 200, 0) 100%)",
    "Ocean": "linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(0, 0, 255) 100%)",
    "Viridis": "linear-gradient(90deg, rgb(128, 0, 128) 0%, rgb(0, 0, 255) 25%, rgb(0, 128, 128) 50%, rgb(0, 255, 0) 75%, rgb(255, 200, 0) 100%)",
    "Jungle": "linear-gradient(90deg, rgb(0, 255, 0) 0%, rgb(34, 139, 34) 50%, rgb(255, 120, 0) 100%)",
    "Spring": "linear-gradient(90deg, rgb(255, 0, 178) 0%, rgb(255, 40, 0) 50%, rgb(255, 200, 0) 100%)",
    "Winter": "linear-gradient(90deg, rgb(0, 199, 140) 0%, rgb(0, 255, 50) 100%)",
    "Frost": "linear-gradient(90deg, rgb(0, 0, 255) 0%, rgb(0, 255, 255) 33%, rgb(128, 0, 128) 66%, rgb(255, 0, 178) 99%)",
    "Sunset": "linear-gradient(90deg, rgb(0, 0, 128) 0%, rgb(255, 120, 0) 50%, rgb(255, 0, 0) 100%)",
    "Borealis": "linear-gradient(90deg, rgb(255, 40, 0) 0%, rgb(128, 0, 128) 33%, rgb(0, 199, 140) 66%, rgb(0, 255, 0) 99%)",
    "Rust": "linear-gradient(90deg, rgb(255, 40, 0) 0%, rgb(255, 0, 0) 100%)",
    "Winamp": "linear-gradient(90deg, rgb(0, 255, 0) 0%, rgb(255, 200, 0) 25%, rgb(255, 120, 0) 50%, rgb(255, 40, 0) 75%, rgb(255, 0, 0) 100%)",
}

# The ids of the built-in colors and gradients (ledfx.ids). Stored settings
# refer to them, so an id never changes, and never goes to another one.
LEDFX_COLOR_IDS = {
    "red": "col_0000000001",
    "orange-deep": "col_0000000002",
    "orange": "col_0000000003",
    "yellow": "col_0000000004",
    "yellow-acid": "col_0000000005",
    "green": "col_0000000006",
    "green-forest": "col_0000000007",
    "green-spring": "col_0000000008",
    "green-teal": "col_0000000009",
    "green-turquoise": "col_0000000010",
    "green-coral": "col_0000000011",
    "cyan": "col_0000000012",
    "blue": "col_0000000013",
    "blue-light": "col_0000000014",
    "blue-navy": "col_0000000015",
    "blue-aqua": "col_0000000016",
    "purple": "col_0000000017",
    "pink": "col_0000000018",
    "magenta": "col_0000000019",
    "black": "col_0000000020",
    "white": "col_0000000021",
    "gold": "col_0000000022",
    "hotpink": "col_0000000023",
    "lightblue": "col_0000000024",
    "lightgreen": "col_0000000025",
    "lightpink": "col_0000000026",
    "lightyellow": "col_0000000027",
    "maroon": "col_0000000028",
    "mint": "col_0000000029",
    "olive": "col_0000000030",
    "peach": "col_0000000031",
    "plum": "col_0000000032",
    "sepia": "col_0000000033",
    "skyblue": "col_0000000034",
    "steelblue": "col_0000000035",
    "tan": "col_0000000036",
    "violetred": "col_0000000037",
}

LEDFX_GRADIENT_IDS = {
    "Rainbow": "grd_0000000001",
    "Dancefloor": "grd_0000000002",
    "Plasma": "grd_0000000003",
    "Ocean": "grd_0000000004",
    "Viridis": "grd_0000000005",
    "Jungle": "grd_0000000006",
    "Spring": "grd_0000000007",
    "Winter": "grd_0000000008",
    "Frost": "grd_0000000009",
    "Sunset": "grd_0000000010",
    "Borealis": "grd_0000000011",
    "Rust": "grd_0000000012",
    "Winamp": "grd_0000000013",
}
