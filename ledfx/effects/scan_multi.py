from enum import IntEnum
from typing import Annotated, ClassVar

import numpy as np
from pydantic import Field

from ledfx.color import parse_color
from ledfx.configuration.fields import CoercedFloat, CoercedInt, InForms, OneOf
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Mirror
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.math import ExpFilter
from ledfx.effects.scan_eye import move_eye
from ledfx.effects.settings import (
    BassColor,
    Blur,
    Bounce,
    DimsWithSound,
    HighsColor,
    MidsColor,
    RunnerLength,
    RunnerReactivity,
    UseGradient,
)
from ledfx.utils import Graph

# this is kept as an example of how to use the graph util
# set to True to test, hit flip to trigger graph spawning in browser
# any config change will add a text annotation to the graph
graph_dump = False


class Power(IntEnum):
    LOWS = 0
    MIDS = 1
    HIGH = 2


class Scan:
    def __init__(self, power_func):
        self.scan_pos = 0.0
        self._p_filter = ExpFilter()
        self.returning = False
        self.bar: float = 0
        self.power_func = power_func
        self.power = 0.0
        self.graph = (
            Graph(f"Scan Filter {power_func}", ["p_in", "p_out"], y_title="Power")
            if graph_dump
            else None
        )

    def set_color_scan_cache(self, color):
        self.color_scan_cache = np.array(parse_color(color), dtype=float)
        self.color_scan = self.color_scan_cache


SCAN_MULTI_SOURCES: dict[str, str] = {
    "Power": "power",
    "Melbank": "melbank",
}


class ScanMultiAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Scan Multi"
    CATEGORY = "Classic"
    SUMMARY = (
        "Three short bars, for bass, mids and highs, that run back and forth, faster "
        "as each gets louder."
    )
    SEARCH_WORDS = ("knight rider", "laser", "chase", "race")
    USES_MELBANK_RANGE = True
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll", "gradient_roll_bass"]
    ADVANCED_KEYS = AudioReactiveEffect.ADVANCED_KEYS + [
        "input_source",
        "attack",
        "decay",
        "filter",
    ]

    _sources: ClassVar[dict[str, str]] = SCAN_MULTI_SOURCES

    class Config(GradientEffect.Config):
        blur: Blur = Field(3.0, description="Amount to blur the effect", ge=0.0, le=10)
        mirror: Mirror = Field(False, description="Mirror the effect")
        bounce: Bounce = Field(True, description="bounce the scan")
        scan_width: RunnerLength = Field(
            30, description="Width of scan eye in %", ge=1, le=100
        )
        speed: Annotated[
            CoercedInt,
            InForms(
                help="How fast the bars run. Each is faster the louder its own part "
                "of the sound is, and silence stops it."
            ),
        ] = Field(50, description="Scan base % per second", ge=0, le=100)
        color_low: BassColor = Field("#FF0000", description="Color of low power scan")
        color_mid: MidsColor = Field("#00FF00", description="Color of mid power scan")
        color_high: HighsColor = Field(
            "#0000FF", description="Color of high power scan"
        )
        multiplier: RunnerReactivity = Field(
            3.0, description="Speed impact multiplier", ge=0.0, le=5.0
        )
        color_intensity: DimsWithSound = Field(
            True, description="Adjust color intensity based on audio power"
        )
        use_grad: UseGradient = Field(
            False, description="Use colors from gradient selector"
        )
        input_source: Annotated[
            str,
            OneOf(list(SCAN_MULTI_SOURCES.keys())),
            InForms(
                title="Bass, mids and highs from",
                help="Which sounds each of the three bars listens to.",
                choice_help={
                    "Melbank": "From its lowest to its highest frequency, in three parts.",
                },
            ),
        ] = Field("Power", description="Audio processing source for low, mid, high")
        attack: Annotated[
            CoercedFloat,
            InForms(
                title="Rise speed",
                help="How fast the bars follow when the sound gets louder. Only works "
                "with Smoothing.",
            ),
        ] = Field(
            0.9,
            description="Filter damping on attack, lower number is more",
            ge=0.01,
            le=0.99999,
        )
        decay: Annotated[
            CoercedFloat,
            InForms(
                title="Fall speed",
                help="How fast the bars follow when the sound gets quieter. Only works "
                "with Smoothing.",
            ),
        ] = Field(
            0.7,
            description="Filter damping on decay, lower number is more",
            ge=0.01,
            le=0.99999,
        )
        filter: Annotated[
            bool,
            InForms(title="Smoothing", help="The bars follow the sound more calmly."),
        ] = Field(False, description="Enable damping filters on attack and decay")

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        self.scans = [
            Scan("lows_power"),
            Scan("mids_power"),
            Scan("high_power"),
        ]
        self.flip_was = config.flip
        super().__init__(ledfx, config)

    def on_activate(self, pixel_count):
        self.last_time = self.now
        self._set_colors()

    def config_updated(self, config):
        super().config_updated(config)
        self.scans[Power.LOWS].set_color_scan_cache(self.config.color_low)
        self.scans[Power.MIDS].set_color_scan_cache(self.config.color_mid)
        self.scans[Power.HIGH].set_color_scan_cache(self.config.color_high)

        for scan in self.scans:
            new = self.create_filter(
                alpha_decay=self.config.decay,
                alpha_rise=self.config.attack,
            )
            new.value = scan._p_filter.value
            scan._p_filter = new
        if self._virtual is not None:  # else on_activate does, with the pixel count
            self._set_colors()

        if graph_dump:
            for scan in self.scans:
                if scan.graph is None:
                    continue
                if self.config.flip != self.flip_was:
                    scan.graph.dump_graph(self._ledfx.config_dir, "Flip")
                scan.graph.append_tag("Config changed", scan.power, color="red")
            self.flip_was = self.config.flip

    def audio_data_updated(self, data):
        if self.config.input_source == "Melbank":
            self.scans[0].power, self.scans[1].power, self.scans[2].power = (
                2 * np.mean(i) for i in self.melbank_thirds(filtered=False)
            )
        else:
            for scan in self.scans:
                scan.power = getattr(data, scan.power_func)() * 2

        for scan in self.scans:
            if scan.graph is not None:
                scan.graph.append_by_key("p_in", scan.power)
            if self.config.filter:
                scan.power = scan._p_filter.update(scan.power)
            if scan.graph is not None:
                scan.graph.append_by_key("p_out", scan.power)

            scan.bar = scan.power * self.config.multiplier
        self._set_colors()

    def _set_colors(self) -> None:
        for scan in self.scans:
            if self.config.use_grad:
                gradient_pos = (scan.scan_pos / self.pixel_count) % 1
                scan.color_scan = self.get_gradient_color(gradient_pos)
            else:
                scan.color_scan = scan.color_scan_cache

            if self.config.color_intensity:
                scan.color_scan = scan.color_scan * min(1.0, scan.power)

    def render(self):
        step_per_sec = self.pixel_count / 100.0 * self.config.speed
        base_step_size = self.passed * step_per_sec

        scan_width_pixels = max(
            1, int(self.pixel_count / 100.0 * self.config.scan_width)
        )

        self.pixels[0 : self.pixel_count] = 0  # get_pixels adds the background

        for scan in self.scans:
            step_size = base_step_size * scan.bar

            scan.scan_pos, scan.returning = move_eye(
                scan.scan_pos,
                scan.returning,
                step_size,
                strip_length=self.pixel_count,
                eye_width=scan_width_pixels,
                bounce=self.config.bounce,
            )
            pixel_pos = int(scan.scan_pos)

            # actually render
            self.pixels[
                pixel_pos : min(pixel_pos + scan_width_pixels, self.pixel_count)
            ] += scan.color_scan

            if not self.config.bounce:
                overflow = (pixel_pos + scan_width_pixels) - self.pixel_count
                if overflow > 0:
                    self.pixels[:overflow] += scan.color_scan
