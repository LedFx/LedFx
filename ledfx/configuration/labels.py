"""What people call the values of a choice, by the name of the setting. A setting that
says it itself, with InForms(labels=…), goes by that."""

from collections.abc import Mapping

_FITTED = {"2d full": "Stretched to fit", "2d tile": "Repeated as tiles"}

LABELS: Mapping[str, Mapping[str, str]] = {
    "align": {
        "left": "From the start",
        "right": "From the end",
        "invert": "From both ends",
        "center": "From the middle",
    },
    "background_mode": {
        "additive": "Added to the picture",
        "overwrite": "Behind the picture",
    },
    "background_stretch": _FITTED,
    "beat_skip": {"none": "None", "odds": "Odd beats", "even": "Even beats"},
    "coeffs_type": {
        "matt_mel": "Mel scale (Matt)",
        "triangle": "Mel scale (triangles)",
        "bark": "Bark scale",
        "mel": "Mel scale (Slaney)",
        "htk": "Mel scale (HTK)",
        "scott": "Mel matrix (Scott)",
        "scott_mel": "Mel scale (Scott)",
    },
    "draw": {"Points": "Points", "Lines": "Lines", "Fill": "Filled"},
    "ease_method": {
        "ease_in_out": "Slow at both ends",
        "ease_in": "Slow at the start",
        "ease_out": "Slow at the end",
        "linear": "Same speed all the way",
    },
    "foreground_stretch": _FITTED,
    "frequency_range": {
        "Beat": "Deep bass",
        "Bass": "Upper bass",
        "Lows (beat+bass)": "All of the bass",
        "Mids": "Mids",
        "High": "Highs",
    },
    "health_checks": {
        "All": "Both",
        "Dead": "When nothing moves any more",
        "Oscillating": "When it repeats itself",
        "None": "None",
    },
    "input_source": {
        "Power": "Power of the lows, mids and highs",
        "Melbank": "Average of each third of the bands",
    },
    "mask_stretch": _FITTED,
    "mixing_mode": {
        "additive": "The colors add up",
        "overlap": "The higher covers the lower",
    },
    "mode": {
        "bounce": "Back and forth",
        "wipe": "Wipe",
        "in-out": "In and out",
        "sequence": "In order",
        "shuffle": "Shuffled",
    },
    "modulation_effect": {"sine": "Wave", "breath": "Longer and shorter"},
    "onset_method": {
        "energy": "Energy",
        "hfc": "High-frequency content (hfc)",
        "complex": "Complex domain",
        "phase": "Phase",
        "wphase": "Weighted phase (wphase)",
        "specdiff": "Spectral difference",
        "kl": "Kullback-Leibler",
        "mkl": "Kullback-Leibler, modified",
        "specflux": "Spectral flux",
        "superflux": "SuperFlux",
    },
    "power_gradient": {
        "Off": "By its place",
        "Solid": "By how loud the bar is",
        "Progressive": "Along the whole height",
        "Stretch": "Along each bar",
    },
    "pulse_strip": {"Off": "Off", "Lows": "Lows", "Mids": "Mids", "Highs": "Highs"},
    "raindrop_animation": {"Blob": "Blob", "Laser": "Laser", "Ripple": "Ripple"},
    "resize_method": {
        "Fastest": "Fastest",
        "Fast": "Fast",
        "Slow": "Slow",
        "Slowest": "Slowest",
    },
    "scroll_direction": {
        "Right to Left": "Right to left",
        "Left to Right": "Left to right",
    },
    "strobe_frequency": {
        "1/1 (.,. )": "1",
        "1/2 (.-. )": "2",
        "1/4 (.o. )": "4",
        "1/8 (◉◡◉ )": "8",
        "1/16 (◉﹏◉ )": "16",
        "1/32 (⊙▃⊙ )": "32",
    },
    "sync_mode": {"DDP": "DDP", "UDP": "UDP", "TCP": "TCP", "E131": "E1.31"},
    "text_effect": {
        "Side Scroll": "Side scroll",
        "Spokes": "Spokes",
        "Carousel": "Carousel",
        "Wave": "Wave",
        "Pulse": "Pulse",
        "Fade": "Fade",
    },
    "transition_mode": {
        "Add": "Crossfade",
        "Dissolve": "Dissolve",
        "Push": "Push",
        "Slide": "Slide",
        "Iris": "Iris",
        "Through White": "Through white",
        "Through Black": "Through black",
        "None": "None",
    },
    "udp_packet_type": {
        "DRGB": "DRGB",
        "WARLS": "WARLS",
        "DRGBW": "DRGBW",
        "DNRGB": "DNRGB",
        "adaptive_smallest": "Whichever is smallest",
        "RGB (HyperHDR)": "RGB (HyperHDR)",
    },
    "value_source": {
        "BPM": "BPM",
        "BPM Confidence": "How sure LedFx is of the BPM",
        "Time (HH:MM)": "Time (hours, minutes)",
        "Time (HH:MM:SS)": "Time (hours, minutes, seconds)",
    },
    "variant": {
        "led_safe": "As on the cover",
        "led_punchy": "Stronger",
        "led_max": "Strongest",
    },
    "white_mode": {
        "None": "The strip has no white",
        "Zero": "White stays off",
        "Brighter": "White on top of the colors",
        "Accurate": "White in place of mixed white",
    },
}


def labels_for(setting: str, values: object) -> dict[str, str] | None:
    """For the enum of a setting. None unless every value has a label: an extension's
    setting can have the name of one of LedFx's, and values of its own."""
    known = LABELS.get(setting, {})
    if not isinstance(values, list) or not values or not known.keys() >= set(values):
        return None
    return {value: known[value] for value in values}
