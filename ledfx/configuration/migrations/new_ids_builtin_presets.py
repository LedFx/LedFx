"""The ids of the built-in presets of each effect type when the step to
new ids was made.

The step needs them since a built-in preset wins over a user preset with the
same id. It can't read ledfx.presets, which changes: a released step must give
the same result for ever. Every effect also has "reset", its default settings.
"""

BUILTIN_PRESETS: dict[str, frozenset[str]] = {
    "bar": frozenset(
        [
            "Rainbow-lr",
            "bouncing-blues",
            "passing-by",
            "plasma-cascade",
            "smooth-bounce",
        ]
    ),
    "blade_power_plus": frozenset(["ocean-bass", "orange-hi-hat", "purplered-bass"]),
    "bleep": frozenset(["pipe"]),
    "concentric": frozenset(["fire-explosion", "ocean-implosion", "rainbow-explosion"]),
    "digitalrain2d": frozenset(
        ["matrix-fat", "matrix-tint", "rainbow", "rgb", "snowfield"]
    ),
    "energy": frozenset(
        ["clear-sky", "smooth-plasma", "smooth-rainbow", "snappy-blues"]
    ),
    "equalizer2d": frozenset(
        ["cold", "earth", "flare", "gothic", "inflamed", "mountain", "neon"]
    ),
    "fade": frozenset(["blues", "calm-reds", "rainbow-cycle", "red-to-blue", "sunset"]),
    "filter": frozenset(
        ["beat-thunder", "bright-high", "green-mid", "rainbow-roll", "red-low"]
    ),
    "flame2d": frozenset(
        ["bass-red", "fire", "high-blue", "mid-green", "plague", "rgb"]
    ),
    "gifplayer": frozenset(
        ["chicken", "dj-bird", "fireworks", "rainbow-moon", "wled-akemi"]
    ),
    "gradient": frozenset(
        [
            "Rainbow-roll",
            "breathing",
            "falling-blues",
            "rolling-sunset",
            "spectrum",
            "twister",
            "waves",
        ]
    ),
    "imagespin": frozenset(["artwork"]),
    "keybeat2d": frozenset(
        [
            "beat-cat",
            "blade",
            "bruce",
            "bumble",
            "caddyshack",
            "dance",
            "dj bird",
            "moonman",
            "nyan",
            "phoebe",
            "saturday",
            "snoopy",
            "sponge",
            "zilla",
        ]
    ),
    "magnitude": frozenset(
        ["cold-fire", "jungle-cascade", "lively", "rolling-rainbow", "warm-bass"]
    ),
    "melt": frozenset(["bladesmooth", "purple-red"]),
    "multiBar": frozenset(
        ["Rainbow-oscillation", "bright-cascade", "falling-blues", "red-blue-expanse"]
    ),
    "noise2d": frozenset(["acid", "blood", "rgb"]),
    "number": frozenset(["clock"]),
    "plasma2d": frozenset(["aprilnight"]),
    "plasmawled": frozenset(["snowcrash"]),
    "rain": frozenset(
        ["cold-drops", "meteor-shower", "prismatic", "ripples", "smooth-rwb"]
    ),
    "rainbow": frozenset(["cascade", "crawl", "faded", "gentle", "slow-roll"]),
    "real_strobe": frozenset(
        ["bass_only", "color-shift", "dancefloor", "extreme", "glitter", "strobe_only"]
    ),
    "scan": frozenset(["painbow"]),
    "scroll": frozenset(
        [
            "cold-crawl",
            "dynamic-rgb",
            "fast-hits",
            "gentle-rgb",
            "icicles",
            "rays",
            "warmth",
        ]
    ),
    "scroll_plus": frozenset(
        [
            "cold-crawl",
            "dynamic-rgb",
            "fast-hits",
            "gentle-rgb",
            "icicles",
            "rays",
            "warmth",
        ]
    ),
    "singleColor": frozenset(
        [
            "black",
            "blue",
            "cyan",
            "green",
            "magenta",
            "orange",
            "pink",
            "red",
            "red-waves",
            "steel-pulse",
            "turquoise-roll",
            "yellow",
        ]
    ),
    "smoke2d": frozenset(["ash", "broil", "rgb", "storm"]),
    "spotlight": frozenset(["club-drop-max", "club-smooth", "small-spotlights"]),
    "strobe": frozenset(
        ["aggro-red", "blues-on-the-beat", "fast-strobe", "faster-strobe", "painful"]
    ),
    "template2d": frozenset(["test"]),
    "waterfall2d": frozenset(["acid", "dark-sky", "ocean-view", "rgb"]),
    "wavelength": frozenset(
        [
            "classic",
            "greens",
            "icy",
            "plasma",
            "rolling-blues",
            "rolling-warmth",
            "sunset-sweep",
        ]
    ),
}


def is_builtin_preset(effect_type: object, preset_id: str) -> bool:
    if preset_id == "reset":
        return True
    if not isinstance(effect_type, str):
        return False
    return preset_id in BUILTIN_PRESETS.get(effect_type, frozenset())
