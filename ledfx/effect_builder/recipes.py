"""Ready-made effects to start from: people copy one and change it."""

from collections.abc import Sequence
from dataclasses import dataclass

from ledfx.effect_builder.description import Document
from ledfx.effect_builder.node_types import Suits

_RAINBOW = "grd_0000000001"
_OCEAN = "grd_0000000004"
_SUNSET = "grd_0000000010"
_BOREALIS = "grd_0000000011"
_WINAMP = "grd_0000000013"


@dataclass(frozen=True)
class Recipe:
    # Stays the same for good.
    id: str
    name: str
    help: str
    suits: Suits
    definition: Document


def _node(
    node_id: str, node_type: str, name: str | None = None, **params: object
) -> dict[str, object]:
    node: dict[str, object] = {"id": node_id, "type": node_type, "params": params}
    return node if name is None else {**node, "name": name}


def _layer(
    layer_id: str,
    image: str,
    below: str | None = None,
    mask: str | None = None,
    **params: object,
) -> dict[str, object]:
    inputs = {"image": image, "below": below, "mask": mask}
    used = {name: node_id for name, node_id in inputs.items() if node_id is not None}
    return {"id": layer_id, "type": "layer", "inputs": used, "params": params}


def _dial(
    node: str, param: str, label: str, dial_id: str | None = None
) -> dict[str, object]:
    return {
        "id": dial_id or f"{node}_{param}",
        "node": node,
        "param": param,
        "label": label,
    }


def _effect(effect_type: str, **settings: object) -> dict[str, object]:
    """What a node shows that shows one of LedFx's own."""
    return {"type": effect_type, "config": settings}


def _dial_inside(
    node: str, setting: str, label: str, dial_id: str | None = None
) -> dict[str, object]:
    """Of a setting of the effect that the node shows."""
    dial = _dial(node, "effect", label, dial_id or f"{node}_{setting}")
    return {**dial, "setting": setting}


def _main_colors(node: str, label: str) -> dict[str, object]:
    """Has the name of the setting that the colors of an album, and a change of
    all effects at once, go to."""
    return _dial(node, "gradient", label, "gradient")


def _definition(
    *nodes: dict[str, object], dials: Sequence[dict[str, object]]
) -> Document:
    """The last node is the output."""
    return {
        "version": 1,
        "nodes": list(nodes),
        "output": nodes[-1]["id"],
        "dials": list(dials),
    }


RECIPES: Sequence[Recipe] = (
    Recipe(
        "bass-wave",
        "Bass wave",
        "Slow waves that light up with the bass",
        Suits.BOTH,
        _definition(
            _node(
                "waves",
                "waves",
                "Waves",
                gradient=_OCEAN,
                width=0.4,
                brightness={"follow": "bass", "from": 0.2, "to": 1},
            ),
            _layer("waves_layer", "waves"),
            dials=[
                _main_colors("waves", "Colors"),
                _dial("waves", "width", "Width"),
                _dial("waves", "speed", "Speed"),
            ],
        ),
    ),
    Recipe(
        "kick-sparks",
        "Kick sparks",
        "Dim clouds, and a burst of sparks on every kick",
        Suits.BOTH,
        _definition(
            _node("clouds", "noise", "Clouds", gradient=_BOREALIS, brightness=0.3),
            _node("sparks", "sparks", "Sparks", on="kick", rate=0, burst=0.15),
            _layer("clouds_layer", "clouds"),
            _layer("sparks_layer", "sparks", below="clouds_layer", mode="add"),
            dials=[
                _main_colors("clouds", "Clouds"),
                _dial("sparks", "gradient", "Sparks"),
                _dial("sparks", "burst", "Sparks in a burst"),
            ],
        ),
    ),
    Recipe(
        "breathing-colors",
        "Breathing colors",
        "Colors that come and go slowly, without any sound",
        Suits.BOTH,
        _definition(
            _node(
                "colors",
                "gradient",
                "Colors",
                gradient=_SUNSET,
                mirrored=True,
                speed=0.05,
                brightness={"formula": "0.25 + 0.75 * wave(t / 6)"},
            ),
            _layer("colors_layer", "colors"),
            dials=[
                _main_colors("colors", "Colors"),
                _dial("colors", "speed", "Speed"),
            ],
        ),
    ),
    Recipe(
        "loudness-meter",
        "Loudness meter",
        "A bar that fills with the volume",
        Suits.BOTH,
        _definition(
            _node("dark", "solid", "Behind", color="#000018"),
            _node(
                "bar",
                "bars",
                "Bar",
                gradient=_WINAMP,
                count=1,
                fill={"follow": "volume", "from": 0, "to": 1},
                softness=0.1,
            ),
            _layer("dark_layer", "dark"),
            _layer("bar_layer", "bar", below="dark_layer"),
            dials=[
                _main_colors("bar", "Bar"),
                _dial("dark", "color", "Behind it"),
                _dial("bar", "angle", "Angle"),
            ],
        ),
    ),
    Recipe(
        "starry-night",
        "Starry night",
        "Stars that twinkle against a deep blue",
        Suits.BOTH,
        _definition(
            _node("sky", "solid", "Sky", color="#000022"),
            _node("stars", "sparks", "Stars", rate=0.08, fade_ms=1500),
            _layer("sky_layer", "sky"),
            _layer("stars_layer", "stars", below="sky_layer", mode="add"),
            dials=[
                _main_colors("stars", "Stars"),
                _dial("sky", "color", "Sky"),
                _dial("stars", "rate", "How many stars"),
            ],
        ),
    ),
    Recipe(
        "tones-in-color",
        "Tones in color",
        "The sound from the middle outwards, low tones first",
        Suits.BOTH,
        _definition(
            _node("tones", "spectrum", "Tones", gradient=_RAINBOW, mirrored=True),
            _layer("tones_layer", "tones"),
            dials=[
                _main_colors("tones", "Colors"),
                _dial("tones", "mirrored", "Mirrored"),
                _dial("tones", "fall_ms", "Fall (ms)"),
            ],
        ),
    ),
    Recipe(
        "kick-ring",
        "Kick ring",
        "A ring that jumps out with every kick, on moving colors",
        Suits.MATRIX,
        _definition(
            _node("colors", "gradient", "Colors", gradient=_RAINBOW, angle=45),
            _node(
                "ring",
                "shape",
                "Ring",
                shape="ring",
                size={"follow": "kick", "from": 0.3, "to": 1.2},
                thickness=0.25,
                softness=0.4,
            ),
            _layer("ring_layer", "colors", mask="ring"),
            dials=[
                _main_colors("colors", "Colors"),
                _dial("ring", "thickness", "Thickness"),
                _dial("colors", "speed", "Speed"),
            ],
        ),
    ),
    Recipe(
        "dancing-colors",
        "Dancing colors",
        "The next color of the rainbow on every beat, as in the Caramelldansen videos",
        Suits.BOTH,
        _definition(
            _node("steps", "steps", "Colors", gradient=_RAINBOW),
            _layer("steps_layer", "steps"),
            dials=[
                _main_colors("steps", "Colors"),
                _dial("steps", "beats", "Beats for each color"),
                _dial("steps", "count", "How many colors"),
                _dial("steps", "fade_ms", "Fade (ms)"),
            ],
        ),
    ),
    Recipe(
        "blend-two-effects",
        "Blend two effects",
        "One effect in the letters of a text, and another one behind them. You can "
        "change the text and both effects",
        Suits.MATRIX,
        _definition(
            _node(
                "background",
                "effect",
                "Background",
                effect=_effect("noise2d", gradient=_OCEAN, brightness=0.5),
            ),
            _node(
                "foreground",
                "effect",
                "Foreground",
                effect=_effect("plasma2d", gradient=_SUNSET),
            ),
            _node("mask", "effect", "Mask", effect=_effect("texter2d")),
            _layer("background_layer", "background"),
            _layer(
                "foreground_layer", "foreground", below="background_layer", mask="mask"
            ),
            dials=[
                _dial_inside(
                    "foreground", "gradient", "Colors of the letters", "gradient"
                ),
                _dial_inside("background", "gradient", "Colors behind them"),
                _dial_inside("mask", "text", "Text"),
            ],
        ),
    ),
)
