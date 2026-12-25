"""Settings that several effects have. Each has one name and one help, written here once.
docs/developer/setting_texts.md has the words."""

from typing import Annotated, Literal

from ledfx.configuration.fields import CoercedFloat, CoercedInt, Color, InForms

Blur = Annotated[
    CoercedFloat,
    InForms(
        help="Lets LEDs beside each other run into one another, for soft edges. "
        "0: sharp."
    ),
]
BackgroundColor = Annotated[
    Color,
    InForms(
        title="Background color",
        help="Is mixed into the picture, and shows alone where the effect draws "
        "nothing. Black: no background.",
    ),
]

# The three parts of the sound that an effect has a color each for.
BassColor = Annotated[
    Color,
    InForms(title="Color of the bass", help="For low sounds, such as a kick drum."),
]
MidsColor = Annotated[
    Color,
    InForms(
        title="Color of the mids", help="For sounds in the middle, such as voices."
    ),
]
HighsColor = Annotated[
    Color,
    InForms(title="Color of the highs", help="For high sounds, such as cymbals."),
]

BarCount = Annotated[
    CoercedInt,
    InForms(
        title="Bars",
        help="How many bars there are, each for its own range of the sound, from bass "
        "to treble.",
    ),
]
ShowsLoudest = Annotated[
    bool,
    InForms(
        help="Each bar shows the loudest sound in its range. Off: the average of them."
    ),
]
UseGradient = Annotated[
    bool,
    InForms(
        title="Use the gradient",
        help="Takes the colors from the gradient. Off: from the colors that are set "
        "one by one.",
    ),
]
BeatFade = Annotated[
    CoercedFloat,
    InForms(
        title="Fade speed of a beat",
        help="How fast what a beat does wears off. Higher is short and sharp, lower is "
        "long and soft.",
    ),
]
EaseMethod = Annotated[
    Literal["ease_in_out", "ease_in", "ease_out", "linear"],
    InForms(
        title="Pace within a beat",
        help="How the bar gets faster and slower on its way.",
    ),
]
ColorStep = Annotated[
    CoercedFloat,
    InForms(
        title="Color step",
        help="How far each new color is from the last one in the gradient: at "
        "25%, a quarter of it.",
        percent_of=1,
    ),
]

# Of the bars that run along the light in the scans.
Bounce = Annotated[
    bool,
    InForms(
        help="At the end it turns and comes back. Off: it starts again at the beginning."
    ),
]
RunnerLength = Annotated[
    CoercedInt,
    InForms(
        title="Length of the bar",
        help="How much of the light it covers.",
        percent_of=100,
    ),
]
RunnerColor = Annotated[
    Color,
    InForms(
        title="Color of the bar",
        help="You see no change while Use the gradient is on.",
    ),
]
RunnerReactivity = Annotated[
    CoercedFloat,
    InForms(
        title="Reactivity",
        help="How much faster the bar runs the louder the sound is. At 0 it stands still.",
    ),
]
DimsWithSound = Annotated[
    bool,
    InForms(
        title="Dim with the sound", help="Gets darker when the sound gets quieter."
    ),
]
