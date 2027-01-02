import logging
from datetime import datetime
from typing import Annotated, ClassVar

import numpy as np
from PIL import ImageFont
from pydantic import Field

from ledfx.configuration.fields import CoercedInt, InForms, OneOf
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.texter2d import TEXT_EFFECT_MAPPING, Texter2d
from ledfx.effects.utils.words import FONT_MAPPINGS, Sentence
from ledfx.utils import Teleplot

_LOGGER = logging.getLogger(__name__)

# Mapping of display value options to their respective update methods
NUMBER_VALUE_SOURCES: dict[str, str] = {
    "BPM": "update_bpm",
    "BPM Confidence": "update_bpm_confidence",
    "Time (HH:MM)": "update_time_hhmm",
    "Time (HH:MM:SS)": "update_time_hhmmss",
}

# In pixels. Smaller text can't be read, so Number doesn't look for a size below it.
SMALLEST_FONT = 4


def largest_font_size(
    font_path: str, text: str, largest: int, space: tuple[int, int]
) -> int:
    """
    Return the largest font size, from `largest` down, at which `text` fits in `space`.

    Text grows almost evenly with its size, so one that is too large tells which sizes
    can't fit either. Hinting makes each character less than two pixels wider or narrower
    than that, and the line less than three pixels taller or lower, at either size. The
    spare pixels leave room for both.
    """
    width, height = space
    spare_width, spare_height = 2 * (len(text) + 1), 3
    size = largest
    while size >= SMALLEST_FONT:
        try:
            box = ImageFont.truetype(font_path, size).getbbox(text)
        except Exception:  # noqa: BLE001
            size -= 1
            continue
        text_width = box[2] - box[0]
        text_height = box[3] - box[1]
        if text_width <= width and text_height <= height:
            return size
        size = min(
            size - 1,
            int((width + spare_width) * size // max(text_width - spare_width, 1)),
            int((height + spare_height) * size // max(text_height - spare_height, 1)),
        )
    return SMALLEST_FONT


class Number(Texter2d):
    """
    Display a numeric value at maximum text size on a matrix for diagnostic purposes.

    This effect inherits from Texter2d and automatically formats and displays a numeric
    value at the largest possible size that fits on the matrix. The text updates every
    render frame to show real-time diagnostic information.

    The display value can be set externally by modifying self.display_value.
    """

    NAME = "Number"
    CATEGORY = "Diagnostic"
    SUMMARY = "Shows the tempo of the music in beats per minute, or the time."
    SEARCH_WORDS = ("bpm", "clock", "counter", "digits", "text")

    VALUE_SOURCE_MAPPING: ClassVar[dict[str, str]] = NUMBER_VALUE_SOURCES

    # Hide parent effect-specific options that don't apply to numeric display
    HIDDEN_KEYS = Texter2d.HIDDEN_KEYS + [
        "text",
        "text_effect",
        "option_1",
        "option_2",
        "value_option_1",
        "speed_option_1",
        "scroll_direction",
        "alpha",
        "use_gradient",
        "impulse_decay",
        "multiplier",
        "gradient_roll",
        "gradient_roll_bass",
        "height_percent",
        "gradient",
    ]

    ADVANCED_KEYS = Texter2d.ADVANCED_KEYS + [
        "resize_method",
        "font",
        "text_color",
        "background_brightness",
        "background_mode",
        "background_color",
    ]

    class Config(Texter2d.Config):
        value_source: Annotated[
            str,
            OneOf(list(NUMBER_VALUE_SOURCES.keys())),
            InForms(title="What to show", help="The number that the light shows."),
        ] = Field(
            next(iter(NUMBER_VALUE_SOURCES)),
            description="Source of the value to display",
        )
        whole_digits: Annotated[
            CoercedInt,
            InForms(
                title="Digits before the point",
                help="The text leaves room for this many, so it keeps its size when "
                "the number changes.",
            ),
        ] = Field(
            3,
            description="Number of digits to reserve before decimal point (for stable text size)",
            ge=1,
            le=10,
        )
        decimal_digits: Annotated[
            CoercedInt,
            InForms(title="Digits after the point", help="0: whole numbers only."),
        ] = Field(
            2,
            description="Number of digits to display after decimal point (for stable text size)",
            ge=0,
            le=6,
        )
        negative: Annotated[
            bool,
            InForms(title="Minus sign", help="Shows one in front of numbers below 0."),
        ] = Field(
            False,
            description="Support negative values (include negative sign in sizing)",
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        # Initialize display value that can be set externally
        self.display_value = 0.0
        super().__init__(ledfx, config)

    def config_updated(self, config):
        """Update configuration and regenerate sentence with formatted number."""
        super().config_updated(config)
        # At speed 0 it has the number stand still in the middle.
        self.text_effect_funcs = TEXT_EFFECT_MAPPING["Side Scroll"]

        self.digits_before = self.config.whole_digits
        self.digits_after = self.config.decimal_digits
        self.negative = self.config.negative

        self.value_update_method = self.VALUE_SOURCE_MAPPING[self.config.value_source]
        self.is_time_hhmm = self.config.value_source == "Time (HH:MM)"
        self.is_time_hhmmss = self.config.value_source == "Time (HH:MM:SS)"
        # A time string left over from a time mode cannot be formatted as a number.
        if not (self.is_time_hhmm or self.is_time_hhmmss) and isinstance(
            self.display_value, str
        ):
            self.display_value = 0.0

    def update_time_hhmm(self, data=None):
        """Update display value with current time as HH:MM string."""
        self.display_value = datetime.now().astimezone().strftime("%H:%M")

    def update_time_hhmmss(self, data=None):
        """Update display value with current time as HH:MM:SS string."""
        self.display_value = datetime.now().astimezone().strftime("%H:%M:%S")

    def audio_data_updated(self, data):
        """
        Update display value based on audio data.

        Calls the configured value update method to populate self.display_value.
        """
        # Call the selected update method to populate display_value
        getattr(self, self.value_update_method)(data)

    def update_bpm(self, data):
        """Update display value with current BPM."""
        self.display_value = self._ledfx.audio_service.tempo_bpm()
        Teleplot.send(f"BPM:{self.display_value}")

    def update_bpm_confidence(self, data):
        """Update display value with BPM detection confidence."""
        self.display_value = self._ledfx.audio_service.tempo_confidence()
        if not np.isnan(self.display_value):
            Teleplot.send(f"BPM_Conf:{self.display_value:.3f}")
        else:
            _LOGGER.error("BPM Confidence: NaN")

    def _format_number(self, value, digits_before, digits_after):
        """
        Format a number or time string for display.
        Handles negative sign and overflow pattern.
        """
        if self.is_time_hhmm:
            return value if isinstance(value, str) else str(value)
        if self.is_time_hhmmss:
            return value if isinstance(value, str) else str(value)

        negative = value < 0
        if self.negative and negative:
            # Reserve space for sign
            format_str = self._number_format_string(digits_before - 1, digits_after)
            try:
                formatted = format_str.format(abs(value))
            except (ValueError, OverflowError):
                if digits_after > 0:
                    formatted = "#" * (digits_before - 1 + 1 + digits_after)
                else:
                    formatted = "#" * (digits_before - 1)
            # Prepend '-' unless overflow pattern
            if formatted and formatted[0] == "#":
                formatted = "-" + formatted
            else:
                formatted = "-" + formatted
        else:
            format_str = self._number_format_string(digits_before, digits_after)
            try:
                formatted = format_str.format(abs(value))
            except (ValueError, OverflowError):
                if digits_after > 0:
                    formatted = "#" * (digits_before + 1 + digits_after)
                else:
                    formatted = "#" * digits_before
        return formatted

    @staticmethod
    def _number_format_string(digits_before, digits_after):
        """
        Return a format string for a number with the given digit configuration.
        """
        if digits_after > 0:
            total_width = digits_before + 1 + digits_after  # +1 for decimal point
            return f"{{:0{total_width}.{digits_after}f}}"
        else:
            return f"{{:0{digits_before}.0f}}"

    def _calculate_font_size(self):
        """
        Calculate optimal font size for either number or time string.
        """
        if self.is_time_hhmm:
            template_text = "88:88"  # Widest possible HH:MM
        elif self.is_time_hhmmss:
            template_text = "88:88:88"  # Widest possible HH:MM:SS
        else:
            if self.digits_after > 0:
                template_value = float(
                    "9" * self.digits_before + "." + "9" * self.digits_after
                )
            else:
                template_value = float("9" * self.digits_before)
            template_text = self._number_format_string(
                self.digits_before, self.digits_after
            ).format(template_value)
            if self.negative:
                template_text = "-" + template_text

        target_height = round(self.r_height * self.config.height_percent / 100)
        return largest_font_size(
            FONT_MAPPINGS[self.config.font],
            template_text,
            target_height,
            (self.r_width, self.r_height),
        )

    def do_once(self):
        # override here to keep text centered and avoid config reset preset matching issues
        self.speed_option_1 = 0

        """Initialize the sentence object with initial formatted number."""
        # update text before sentence creation
        self._display_text = self._format_number(
            self.display_value, self.digits_before, self.digits_after
        )
        # Call parent do_once which creates the sentence
        self._layout = None
        super().do_once()
        # Calculate and store the optimal font size for the configured digits
        self._font_size = self._calculate_font_size()
        # Recreate the sentence with the optimal font size
        self.sentence = Sentence(
            self._display_text,
            self.config.font,
            self._font_size,
            (self.r_width, self.r_height),
        )
        # Re-initialize positioning for centered display
        self.side_scroll_init()

    def draw(self):
        """
        Draw the numeric display. Updates the text and sentence if the value changed.
        Also updates time value every frame if time mode is selected.
        """
        # Update time value every frame if time mode is selected
        if self.is_time_hhmm:
            self.update_time_hhmm()
        elif self.is_time_hhmmss:
            self.update_time_hhmmss()

        new_text = self._format_number(
            self.display_value, self.digits_before, self.digits_after
        )
        if new_text != self._display_text:
            self._display_text = new_text
            self.sentence = Sentence(
                self._display_text,
                self.config.font,
                self._font_size,
                (self.r_width, self.r_height),
            )
            self.side_scroll_init()
        super().draw()


# Example of how to use this effect with custom values:
#
# To display a custom diagnostic value:
# 1. Get a reference to the effect instance
# 2. Set effect.display_value to your diagnostic value
# 3. The value will be displayed on the next render frame
#
# Example:
#   effect = virtual.active_effect
#   if isinstance(effect, Number):
#       effect.display_value = my_diagnostic_value
