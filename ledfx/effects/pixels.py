import logging
from typing import Annotated, ClassVar

import numpy as np
import psutil
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, CoercedInt, Color, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.settings import BackgroundColor
from ledfx.effects.temporal import TemporalEffect
from ledfx.utils import Teleplot

_LOGGER = logging.getLogger(__name__)

# Pixels is a diagnositc effect to allow the confirmation of order of addressing
# of pixels in a strip.
# For very large displays set pixels to a higher value so more pixels are lit
# and progressed each step


class PixelsEffect(TemporalEffect):
    NAME = "Pixels"
    CATEGORY = "Diagnostic"
    SUMMARY = (
        "Lights a few LEDs after the other, to test the wiring, whatever the "
        "music does."
    )
    SEARCH_WORDS = ("diagnostic", "count", "check", "order", "chase")
    HIDDEN_KEYS: ClassVar[list[str]] = [
        "speed",
        "background_brightness",
        "blur",
        "mirror",
    ]

    class Config(TemporalEffect.Config):
        speed: CoercedFloat = Field(20.0, description="Locked to 20 fps", ge=20, le=20)
        step_period: Annotated[
            CoercedFloat,
            InForms(
                title="Time per step (seconds)",
                help="How long it takes until the next LEDs light up.",
            ),
        ] = Field(
            1.0, description="Time between each pixel step to light up", ge=0.01, le=5.0
        )
        pixels: Annotated[
            CoercedInt,
            InForms(title="LEDs per step", help="How many LEDs light up in each step."),
        ] = Field(1, description="Number of pixels each step", ge=1, le=32)
        background_color: BackgroundColor = Field(
            "#000000", description="Background color"
        )
        pixel_color: Annotated[
            Color, InForms(title="Color of the LEDs", help="Of those that are lit.")
        ] = Field("#FFFFFF", description="Pixel color to light up")
        build_up: Annotated[
            bool,
            InForms(
                title="Keep them lit",
                help="The LEDs of earlier steps stay on until the end is reached. "
                "Off: only those of this step are on.",
            ),
        ] = Field(False, description="Single or building pixels")
        color_blend: Annotated[
            bool,
            InForms(
                title="Blend to a new color",
                help="When you change a color, the light goes over to it with its "
                "transition.",
            ),
        ] = Field(False, description="Restart effect on color change, for transitions")

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.last_cycle_time: float = 20
        self.current_pixel = 0
        self.start_time = self.now
        self.last_memory_log_time = 0.0

    def on_activate(self, pixel_count):
        self.current_pixel = 0
        self.last_cycle_time = 20

    def config_updated(self, config):
        super().config_updated(config)
        self.pixel_color = np.array(parse_color(self.config.pixel_color), dtype=float)

    def effect_loop(self):
        pass_time = self.now - self.start_time
        cycle_time = pass_time % self.config.step_period

        if cycle_time < self.last_cycle_time:
            # A new array: a frame may take the one from before at any time.
            if self.current_pixel == 0 or not self.config.build_up:
                pixels = np.zeros_like(self.pixels)  # get_pixels adds the background
            else:
                pixels = np.array(self.pixels, dtype=float)

            pixels[
                self.current_pixel : min(
                    self.current_pixel + self.config.pixels,
                    self.pixel_count,
                )
            ] = self.pixel_color
            self.pixels = pixels

            self.current_pixel += self.config.pixels

            if self.current_pixel >= self.pixel_count:
                self.current_pixel = 0

        self.last_cycle_time = cycle_time

        # Memory tracking for diagnostic - log every 1 second for runtime analysis
        virtual = self._virtual
        is_due = self.now - self.last_memory_log_time >= 1.0
        if self.logsec.diag and is_due and virtual is not None:
            process = psutil.Process()
            mem_mb = process.memory_info().rss / (1024 * 1024)

            _LOGGER.warning(
                "[MEMORY] %s render loop: %.1f MB",
                virtual.log_name,
                mem_mb,
            )
            Teleplot.send(f"{virtual.id}_MB:{mem_mb}")
            self.last_memory_log_time = self.now
