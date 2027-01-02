"""The types of node that a built effect is made of, with their settings.

A generator draws an image. A layer lays one image over another. A setting has
a title and one line of help, which a client shows as they are.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field

from ledfx.configuration.fields import X_LABELS, JsonExtra
from ledfx.effect_builder.parameters import (
    CLOSED,
    IS_PLAIN,
    Choice,
    Choices,
    Color,
    Gradient,
    Number,
    OwnPictureSrc,
    Setting,
    TextLine,
    Varies,
    share,
)
from ledfx.effects.utils.words import font_now

NODE_ID_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"
NodeId = Annotated[str, Field(pattern=NODE_ID_PATTERN)]

_RAINBOW = "grd_0000000001"
_OCEAN = "grd_0000000004"
_WHITE = "linear-gradient(90deg, #ffffff 0%, #ffffff 100%)"


class Suits(StrEnum):
    STRIP = "strip"
    MATRIX = "matrix"
    BOTH = "both"


class Params(BaseModel):
    """The settings of a node."""

    model_config = CLOSED


class Inputs(BaseModel):
    """The nodes whose images a node uses, by their ids."""

    model_config = CLOSED


class NoInputs(Inputs):
    pass


# ---- settings that several types have --------------------------------------

_Angle = Annotated[
    Setting,
    Number(0, 360),
    Field(description="Its direction on a matrix: 0 is right, 90 is down"),
]
_Speed = Annotated[
    Setting,
    Number(-5, 5),
    Field(description="How many times a second it passes. Below 0 it runs backwards"),
]


class GeneratorParams(Params):
    brightness: Annotated[Setting, share(varies=Varies.PIXEL)] = Field(
        1.0, title="Brightness", description="Darkens the image"
    )


# ---- the generators --------------------------------------------------------


class SolidParams(GeneratorParams):
    color: Color = Field(
        "#ffffff", title="Color", description="What the whole light shows"
    )


class GradientParams(GeneratorParams):
    gradient: Gradient = Field(
        _RAINBOW, title="Colors", description="What moves along the light"
    )
    repeat: Annotated[Setting, Number(0.1, 20)] = Field(
        1.0,
        title="Repeat",
        description="How many times the gradient repeats along the light",
    )
    speed: _Speed = Field(0.1, title="Speed")
    angle: _Angle = Field(0.0, title="Angle")
    offset: Annotated[Setting, share(-1, 1, Varies.PIXEL)] = Field(
        0.0, title="Offset", description="Moves the colors along the gradient"
    )
    mirrored: bool = Field(
        False,
        title="There and back",
        description="Runs through the gradient and back, so there's no hard edge",
    )


# As text, so that parts of a beat stay exact and can be read.
Beats = Literal["1/16", "1/8", "1/4", "1/2", "1", "2", "4", "8", "16"]
_BEATS: Mapping[Beats, str] = {
    "1/16": "1/16 of a beat",
    "1/8": "1/8 of a beat",
    "1/4": "1/4 of a beat",
    "1/2": "1/2 of a beat",
    "1": "1 beat",
    "2": "2 beats",
    "4": "4 beats",
    "8": "8 beats",
    "16": "16 beats",
}


class StepsParams(GeneratorParams):
    gradient: Gradient = Field(
        _RAINBOW, title="Colors", description="The light takes one after the other"
    )
    count: Annotated[int, Field(ge=2, le=24), IS_PLAIN] = Field(
        8,
        title="How many colors",
        description="How many to take from the gradient, evenly spread",
    )
    beats: Annotated[Beats, JsonExtra({X_LABELS: dict(_BEATS)})] = Field(
        "1",
        title="Beats",
        description="How long each color stays. Quick changes of a whole light can harm"
        " people with photosensitive epilepsy",
    )
    fade_ms: Annotated[Setting, Number(0, 2000)] = Field(
        0.0,
        title="Fade (ms)",
        description="How long a color takes to fade into the next",
    )


class WavesParams(GeneratorParams):
    gradient: Gradient = Field(
        _OCEAN, title="Colors", description="From between the waves to their crests"
    )
    width: Annotated[Setting, share(0.02, 4)] = Field(
        0.5, title="Width", description="How much of the light one wave takes"
    )
    speed: _Speed = Field(0.2, title="Speed")
    angle: _Angle = Field(0.0, title="Angle")
    depth: Annotated[Setting, share(varies=Varies.PIXEL)] = Field(
        1.0, title="Depth", description="How clear the light is between the waves"
    )


class BarsParams(GeneratorParams):
    gradient: Gradient = Field(
        _RAINBOW, title="Colors", description="Along the light, from bar to bar"
    )
    count: Annotated[Setting, Number(1, 32)] = Field(
        4.0, title="Bars", description="How many bars fit on the light"
    )
    fill: Annotated[Setting, share()] = Field(
        0.5, title="Filled", description="How much of its space each bar fills"
    )
    softness: Annotated[Setting, share()] = Field(
        0.0, title="Softness", description="How soft the ends of a bar are"
    )
    speed: _Speed = Field(0.0, title="Speed")
    angle: _Angle = Field(0.0, title="Angle")


SparksOn = Literal["never", "onset", "kick", "snare", "hat"]
_SPARKS_ON: Mapping[str, Choice] = {
    "never": Choice("Nothing", "Only the steady sparks"),
    "onset": Choice("Any hit", "When any new sound starts"),
    "kick": Choice("Kick", "When the bass drum is hit"),
    "snare": Choice("Snare", "When the snare drum is hit, or hands clap"),
    "hat": Choice("Hi-hat", "When a hi-hat or cymbal is hit"),
}


class SparksParams(GeneratorParams):
    gradient: Gradient = Field(
        _WHITE, title="Colors", description="Each spark takes one of these"
    )
    rate: Annotated[Setting, Number(0, 5)] = Field(
        0.1,
        title="Steady sparks",
        description="How many times a second each spot lights up",
    )
    on: Annotated[SparksOn, Choices(_SPARKS_ON)] = Field(
        "never", title="Burst on", description="What sets off a burst of sparks"
    )
    burst: Annotated[Setting, share()] = Field(
        0.1, title="Burst", description="How much of the light a burst covers"
    )
    fade_ms: Annotated[Setting, Number(20, 5000)] = Field(
        400.0, title="Fade (ms)", description="How long a spark takes to go out"
    )
    size: Annotated[float, share(0, 0.25, Varies.NEVER)] = Field(
        0.0, title="Size", description="How much of the light a spark takes. 0: one LED"
    )


class NoiseParams(GeneratorParams):
    gradient: Gradient = Field(
        _OCEAN, title="Colors", description="From the lowest to the highest places"
    )
    scale: Annotated[Setting, Number(0.1, 10)] = Field(
        2.0, title="Detail", description="How many patches fit on the light"
    )
    speed: Annotated[Setting, Number(0, 5)] = Field(
        0.3, title="Speed", description="How fast it changes"
    )
    contrast: Annotated[Setting, share()] = Field(
        0.5, title="Contrast", description="How far apart the low and high places are"
    )


SpectrumColors = Literal["place", "level"]
_SPECTRUM_COLORS: Mapping[str, Choice] = {
    "place": Choice("Place", "Low tones get the first colors, high ones the last"),
    "level": Choice("Loudness", "Quiet tones get the first colors, loud ones the last"),
}


class SpectrumParams(GeneratorParams):
    gradient: Gradient = Field(
        _RAINBOW, title="Colors", description="The tones take their colors from it"
    )
    color_by: Annotated[SpectrumColors, Choices(_SPECTRUM_COLORS)] = Field(
        "place",
        title="Colors by",
        description="What decides which color each tone gets",
    )
    bands: Annotated[int, Field(ge=0, le=128), IS_PLAIN] = Field(
        0,
        title="Bands",
        description="How many separate tones it shows. 0: as many as fit",
    )
    mirrored: bool = Field(
        False, title="Mirrored", description="Low tones in the middle"
    )
    rise_ms: Annotated[float, Number(0, 5000, Varies.NEVER)] = Field(
        0.0, title="Rise (ms)", description="How long a tone takes to rise"
    )
    fall_ms: Annotated[float, Number(0, 5000, Varies.NEVER)] = Field(
        200.0, title="Fall (ms)", description="How long a tone takes to fall"
    )


ShapeName = Literal["circle", "square", "diamond", "ring", "line"]
_SHAPES: Mapping[str, Choice] = {
    "circle": Choice("Circle", "A filled circle. On a strip, part of it"),
    "square": Choice("Square", "A filled square"),
    "diamond": Choice("Diamond", "A square on its corner"),
    "ring": Choice("Ring", "The edge of a circle"),
    "line": Choice("Line", "A line across the light, at the set angle"),
}


class ShapeParams(GeneratorParams):
    shape: Annotated[ShapeName, Choices(_SHAPES)] = Field(
        "circle", title="Shape", description="What it draws"
    )
    gradient: Gradient = Field(
        _WHITE, title="Colors", description="From the middle to the edge"
    )
    x: Annotated[Setting, share()] = Field(
        0.5, title="Across", description="Where its middle is: 0% left, 100% right"
    )
    y: Annotated[Setting, share()] = Field(
        0.5, title="Down", description="Where its middle is: 0% top, 100% bottom"
    )
    size: Annotated[Setting, share(0, 2)] = Field(
        0.5, title="Size", description="How much of the light it takes"
    )
    thickness: Annotated[Setting, share(0.01, 1)] = Field(
        0.1, title="Thickness", description="Of a ring or a line"
    )
    angle: Annotated[Setting, Number(0, 360)] = Field(
        0.0, title="Angle", description="Of a line: 0 is upright"
    )
    softness: Annotated[Setting, share()] = Field(
        0.1, title="Softness", description="How soft its edge is"
    )


Font = Literal[
    "Press Start 2P",
    "8bitOperatorPlus8",
    "Blade-5x8",
    "Roboto Regular",
    "Roboto Bold",
    "Roboto Black",
    "Technique",
]
_FONTS: Mapping[str, Choice] = {
    "Press Start 2P": Choice("Press Start 2P", "Wide pixel letters, clear when small"),
    "8bitOperatorPlus8": Choice("8bit Operator", "Pixel letters, narrower"),
    "Blade-5x8": Choice("Blade 5x8", "Pixel letters for very few rows"),
    "Roboto Regular": Choice("Roboto", "Plain letters, for many rows"),
    "Roboto Bold": Choice("Roboto Bold", "Plain letters, thicker"),
    "Roboto Black": Choice("Roboto Black", "Plain letters, very thick"),
    "Technique": Choice("Technique", "Round, technical letters"),
}


class TextParams(GeneratorParams):
    text: TextLine = Field("LedFx", title="Text", description="A single line")
    font: Annotated[Font, BeforeValidator(font_now), Choices(_FONTS)] = Field(
        "Press Start 2P", title="Font", description="How the letters look"
    )
    size: Annotated[float, share(0.1, 4, Varies.NEVER)] = Field(
        1.0,
        title="Size",
        description="How tall a line is. 100%: as tall as the light",
    )
    gradient: Gradient = Field(
        _WHITE, title="Colors", description="From one end of the text to the other"
    )
    speed: Annotated[Setting, Number(-5, 5)] = Field(
        0.25,
        title="Speed",
        description="How many light widths it moves per second. Below 0 it runs "
        "backwards. 0: it stays in its place. If the speed follows the sound or a "
        "formula, 0 stops it where it is",
    )
    gap: Annotated[Setting, share(0, 4)] = Field(
        1.0,
        title="Gap",
        description="How much of the light stays empty before the text repeats",
    )
    x: Annotated[Setting, share()] = Field(
        0.5,
        title="Across",
        description="Where the middle of still text is: 0% left, 100% right",
    )
    y: Annotated[Setting, share()] = Field(
        0.5, title="Down", description="Where its middle is: 0% top, 100% bottom"
    )


Fit = Literal["whole", "fill", "stretch"]
_FITS: Mapping[str, Choice] = {
    "whole": Choice("Whole", "All of it shows. Two sides of the light can stay empty"),
    "fill": Choice("Fill", "Covers the light. Two sides of it can be cut off"),
    "stretch": Choice(
        "Stretch", "Covers the light, stretched out of shape if necessary"
    ),
}
# From half the light to the left to half of it to the right.
_Place = share(-0.5, 1.5)


class PictureParams(GeneratorParams):
    image: OwnPictureSrc = Field(
        "builtin://flame.webp",
        title="Picture",
        description="One of your own or a built-in one, including animated ones",
    )
    fit: Annotated[Fit, Choices(_FITS)] = Field(
        "whole", title="Fit", description="How it fits on a matrix"
    )
    zoom: Annotated[Setting, share(0.1, 10)] = Field(
        1.0, title="Zoom", description="Enlarges it. 100%: as it fits"
    )
    x: Annotated[Setting, _Place] = Field(
        0.5, title="Across", description="Where its middle is: 0% left, 100% right"
    )
    y: Annotated[Setting, _Place] = Field(
        0.5, title="Down", description="Where its middle is: 0% top, 100% bottom"
    )
    speed: Annotated[Setting, Number(-5, 5)] = Field(
        1.0,
        title="Speed",
        description="How fast an animated one plays. 1: as it was made. 0: it stands "
        "still. Below 0 it plays backwards",
    )


class SentEffect(BaseModel):
    """An effect of LedFx with its settings. Those that are left out have their
    defaults."""

    model_config = CLOSED

    type: str
    config: dict[str, object] = {}


class EffectParams(Params):
    effect: SentEffect | None = Field(
        None, title="Effect", description="Which one, with its own settings"
    )


# ---- the layer -------------------------------------------------------------

BlendMode = Literal["normal", "add", "screen", "multiply", "lighten"]
_BLEND_MODES: Mapping[str, Choice] = {
    "normal": Choice("Normal", "Covers what is below"),
    "add": Choice("Add", "Adds its light, for sparks and flashes"),
    "screen": Choice("Screen", "Lightens, and never gets too bright"),
    "multiply": Choice("Multiply", "Darkens: only what both have stays"),
    "lighten": Choice("Lighten", "Shows whichever is brighter"),
}


class LayerInputs(Inputs):
    image: NodeId = Field(title="Image", description="What this layer shows")
    below: NodeId | None = Field(
        None, title="Below", description="What it lies on, if anything"
    )
    mask: NodeId | None = Field(
        None, title="Mask", description="Shows the image only where this one is bright"
    )


class LayerParams(Params):
    mode: Annotated[BlendMode, Choices(_BLEND_MODES)] = Field(
        "normal", title="Mix", description="How it mixes with what is below"
    )
    opacity: Annotated[Setting, share(varies=Varies.PIXEL)] = Field(
        1.0, title="Opacity", description="How much of it shows"
    )
    invert_mask: bool = Field(
        False, title="Invert the mask", description="Shows where the mask is dark"
    )
    mask_cutoff: Annotated[float, share(0.01, varies=Varies.NEVER)] = Field(
        1.0,
        title="Cut-off of the mask",
        description="At 100%, the layer fades with the brightness of the mask. Below "
        "that, each spot either shows or doesn't, and the lower you set it, the "
        "brighter the mask has to be",
    )
    hidden: bool = Field(False, title="Hidden", description="Leaves this layer out")


@dataclass(frozen=True)
class NodeType:
    label: str
    help: str
    suits: Suits
    params: type[Params]
    inputs: type[Inputs] = NoInputs


NODE_TYPES: Mapping[str, NodeType] = {
    "solid": NodeType("Color", "One color", Suits.BOTH, SolidParams),
    "gradient": NodeType(
        "Gradient", "Colors that move along the light", Suits.BOTH, GradientParams
    ),
    "steps": NodeType(
        "Color steps",
        "One color on the whole light, and the next on the beat",
        Suits.BOTH,
        StepsParams,
    ),
    "waves": NodeType("Waves", "Soft waves, clear in between", Suits.BOTH, WavesParams),
    "bars": NodeType(
        "Bars", "Bars side by side. One that fills is a meter", Suits.BOTH, BarsParams
    ),
    "sparks": NodeType(
        "Sparks", "Spots that light up and fade", Suits.BOTH, SparksParams
    ),
    "noise": NodeType("Noise", "Slow patches, like clouds", Suits.BOTH, NoiseParams),
    "spectrum": NodeType(
        "Spectrum",
        "Every tone in the sound, side by side",
        Suits.BOTH,
        SpectrumParams,
    ),
    "shape": NodeType(
        "Shape",
        "A circle, square, ring or line. Good as a mask",
        Suits.BOTH,
        ShapeParams,
    ),
    "text": NodeType(
        "Text",
        "A line of text, still or moving. Good as a mask",
        Suits.MATRIX,
        TextParams,
    ),
    "picture": NodeType(
        "Picture",
        "A picture, still or animated. Good as a mask",
        Suits.MATRIX,
        PictureParams,
    ),
    "effect": NodeType(
        "Effect", "Any LedFx effect, such as Smoke or Plasma", Suits.BOTH, EffectParams
    ),
    "layer": NodeType(
        "Layer",
        "Lays an image over what is below",
        Suits.BOTH,
        LayerParams,
        LayerInputs,
    ),
}
