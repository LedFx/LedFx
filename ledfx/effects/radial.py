import logging
from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import (
    CoercedFloat,
    CoercedInt,
    FromSource,
    InForms,
    OneOf,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.math import mod_1
from ledfx.effects.twod import Twod
from ledfx.utils import nonlinear_log

_LOGGER = logging.getLogger(__name__)

# div zero protection
epsilon = 1e-6


class Radial2d(Twod):
    NAME = "Radial"
    CATEGORY = "Matrix"
    SUMMARY = (
        "Bends what another light shows into a circle, star or polygon, which "
        "can spin with the bass."
    )
    SEARCH_WORDS = ("ring", "round", "spiral", "mandala", "kaleidoscope")
    # add keys you want hidden or in advanced here
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "test",
        "background_color",
        "background_brightness",
        "background_mode",
    ]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + []

    class Config(Twod.Config):
        source_virtual: Annotated[
            str,
            FromSource("virtuals", legacy=True, former_unset="unknown"),
            InForms(
                title="Source light",
                help="The light whose picture it bends into the shape. Until you "
                "choose one, this light stays dark.",
            ),
        ] = Field("", description="The virtual from which to source the 1d pixels")
        edges: Annotated[
            CoercedInt,
            InForms(
                help="0: a circle. 1: straight lines. 2: an oval. From 3 on: a shape "
                "with that many corners."
            ),
        ] = Field(0, description="Edges count of mapping", ge=0, le=8)
        x_offset: Annotated[
            CoercedFloat,
            InForms(
                title="Middle, from left to right",
                help="0% is the left edge and 100% the right one.",
                percent_of=1,
            ),
        ] = Field(0.5, description="X offset for center point", ge=0.0, le=1.0)
        y_offset: Annotated[
            CoercedFloat,
            InForms(
                title="Middle, from top to bottom",
                help="0% is the top and 100% the bottom.",
                percent_of=1,
            ),
        ] = Field(0.5, description="Y offset for center point", ge=0.0, le=1.0)
        twist: Annotated[
            CoercedFloat,
            InForms(
                help="Winds the picture into a spiral. Below 0: the other way round."
            ),
        ] = Field(0, description="twist that thing", ge=-4, le=4)
        polygon: Annotated[
            bool,
            InForms(title="Straight edges", help="From 3 edges on. Off: round leaves."),
        ] = Field(True, description="Use polygonal or radial lobes")
        rotation: Annotated[
            CoercedFloat,
            InForms(
                help="How far the picture is turned, in whole turns: 0.25 is a quarter "
                "of a turn. You see no change while Edges and Twist are 0."
            ),
        ] = Field(0, description="static rotation", ge=-0.5, le=0.5)
        spin: Annotated[
            CoercedFloat,
            InForms(
                help="How fast the sound turns the picture. Below 0: the other way "
                "round."
            ),
        ] = Field(
            0.0,
            description="Spin the radial effect to the audio impulse",
            ge=-1.0,
            le=1.0,
        )
        frequency_range: Annotated[
            str,
            OneOf(list(AudioReactiveEffect.POWER_FUNCS_MAPPING.keys())),
            InForms(help="The part of the sound that turns the picture."),
        ] = Field(
            "Lows (beat+bass)", description="Frequency range for the spin impulse"
        )
        star: Annotated[
            CoercedFloat,
            InForms(
                help="Below 0 the corners get sharper, as those of a star. Above 0 the "
                "edges get wavy. Only with Straight edges, and from 3 edges on."
            ),
        ] = Field(0.0, description="pull polygon points to star shape", ge=-1.0, le=1.0)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        self.bar = 0
        self.virtual = None
        self.spin_total = 0.0
        self.max_radius = None
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)
        self.source_virtual = None
        self.edges = self.config.edges
        self.x_offset = self.config.x_offset
        self.y_offset = self.config.y_offset
        self.twist = self.config.twist
        self.polygon = self.config.polygon
        self.rotation = self.config.rotation
        # bring impulse spin injection into a reasonable range of control
        self.spin = nonlinear_log(self.config.spin, 2) / 10.0
        self.power_func = AudioReactiveEffect.POWER_FUNCS_MAPPING[
            self.config.frequency_range
        ]
        self.star = self.config.star

    def audio_data_updated(self, data):
        self.impulse = getattr(data, self.power_func)()
        self.spin_total += self.impulse * self.spin
        self.spin_total %= 1.0  # keep it in [0, 1)

    def do_once(self):
        super().do_once()

        # Compute center based on normalized offsets
        self.cx = self.r_width * self.x_offset
        self.cy = self.r_height * self.y_offset

        # Create fixed coordinate grid
        y, x = np.indices((self.r_height, self.r_width))
        self.dx = x - self.cx
        self.dy = y - self.cy

        # Precompute base radius from center
        self.radius_base = np.sqrt(self.dx**2 + self.dy**2)

        # Compute maximum radius (used for normalization)
        # Add a small epsilon to avoid division by zero or crossing zero artifacts
        radius_stretch = 1.0 + epsilon
        self.max_radius = np.max(self.radius_base) * radius_stretch

    def draw(self):

        if not self.source_virtual:
            # Try to fetch source_virtual (e.g. on startup race)
            self.source_virtual = self._ledfx.virtuals.get(self.config.source_virtual)

        if self.source_virtual and hasattr(self.source_virtual, "assembled_frame"):
            pixels_in = self.source_virtual.assembled_frame

            # Use precomputed geometry
            dx = self.dx
            dy = self.dy
            radius = self.radius_base.copy()

            # Compute rotation + spin as one angle in radians
            rotate_and_spin = (self.spin_total + self.rotation) % 1.0
            theta = rotate_and_spin * 2 * np.pi

            # Angle and rotation
            angle = np.arctan2(dy, dx)
            angle -= theta
            angle_norm = (angle + np.pi) / (2 * np.pi)  # [0, 1)

            # Radius modulation based on edges
            if self.edges == 1:
                ux = np.cos(theta)
                uy = np.sin(theta)
                radius = np.abs(dx * ux + dy * uy)
            elif self.edges == 2:
                cos_angle = np.cos(angle)
                sin_angle = np.sin(angle)
                modulation = np.sqrt(cos_angle**2 + 0.25 * sin_angle**2)
                radius *= modulation
            elif self.edges >= 3:
                if not self.polygon:
                    modulation = np.cos((self.edges * angle) / 2)
                    radius *= np.abs(modulation)
                else:
                    a = np.pi * 2 / self.edges
                    half_a = a / 2
                    angle_mod = (angle + half_a) % a - half_a
                    polygon_radius = np.cos(np.pi / self.edges) / np.clip(
                        np.cos(angle_mod), epsilon, None
                    )

                    # Optional starburst shaping
                    if self.star != 0:
                        ripple = 1 + self.star * np.cos(self.edges * angle)
                        polygon_radius *= ripple
                    radius /= polygon_radius

            # Normalize and apply twist
            norm_radius = radius / self.max_radius
            twist_index = mod_1(norm_radius + self.twist * angle_norm)

            # Map to strip
            strip = pixels_in.clip(0, 255).astype(np.uint8)
            N = len(strip)
            indices = np.clip((twist_index * N).astype(np.int32), 0, N - 1)

            # Fill image
            rgb_array = strip[indices]
            image = Image.fromarray(rgb_array, mode="RGB")
            self.matrix.paste(image)
