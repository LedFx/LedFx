"""schema_version 9 -> 10: a QLC+ listener names an effect by its type.

A listener that waits for an effect had the name that people see in its filter
({"effect_name": "Rainbow"}), so it would stop working once that effect is
renamed. The type ({"effect_type": "rainbow"}) never changes.

A name that LedFx never had stays, and so does one whose effect has a listener
by its type too: both worked, and still do. What it can't read stays as well.
A second time, it changes nothing.
"""

RawEntry = dict[str, object]

# The names of the effects when this step was made: what a listener's filter
# matched until then. Frozen, also when an effect is renamed. A name that an
# effect had long before (Real Strobe) is not here: no event has it any more.
EFFECT_TYPES_BY_NAME = {
    "Bands": "bands",
    "Bands Matrix": "bands_matrix",
    "Bar": "bar",
    "Blade Power+": "blade_power_plus",
    "Bleep": "bleep",
    "Blender": "blender",
    "Block Reflections": "block_reflections",
    "Blocks": "blocks",
    "BPM Strobe": "strobe",
    "Clone": "clone",
    "Concentric": "concentric",
    "Crawler": "crawler",
    "Digital Rain": "digitalrain2d",
    "Energy": "energy",
    "Energy 2": "energy2",
    "Equalizer": "equalizer",
    "Equalizer2d": "equalizer2d",
    "Fade": "fade",
    "Filter": "filter",
    "Fire": "fire",
    "Flame": "flame2d",
    "Frontend": "frontend",
    "Game of Life": "game_of_life",
    "GIF Player": "gifplayer",
    "Glitch": "glitch",
    "Gradient": "gradient",
    "Hierarchy": "hierarchy",
    "Image": "imagespin",
    "Keybeat2d": "keybeat2d",
    "Lava lamp": "lava_lamp",
    "Magnitude": "magnitude",
    "Marching": "marching",
    "Melt": "melt",
    "Melt and Sparkle": "melt_and_sparkle",
    "Metro": "metro",
    "Multicolor Bar": "multiBar",
    "Noise": "noise2d",
    "Number": "number",
    "Pitch Spectrum": "pitchSpectrum",
    "Pixels": "pixels",
    "Plasma2d": "plasma2d",
    "PlasmaWled2d": "plasmawled",
    "Power": "power",
    "Radial": "radial",
    "Rain": "rain",
    "Rainbow": "rainbow",
    "Random Flash": "random_flash",
    "Scan": "scan",
    "Scan and Flare": "scan_and_flare",
    "Scan Multi": "scan_multi",
    "Scroll": "scroll",
    "Scroll+": "scroll_plus",
    "Single Color": "singleColor",
    "Smoke": "smoke2d",
    "Soap": "soap2d",
    "Spectrum": "spectrum",
    "Spotlight": "spotlight",
    "Strobe": "real_strobe",
    "Texter": "texter2d",
    "Twinklefox": "twinklefox",
    "VuMeter": "vumeter",
    "Water": "water",
    "Waterfall": "waterfall2d",
    "Wavelength": "wavelength",
}


def name_effects_by_type(raw: RawEntry) -> RawEntry:
    integrations = raw.get("integrations")
    if not isinstance(integrations, list):
        return raw
    return {**raw, "integrations": [_integration(entry) for entry in integrations]}


def _integration(entry: object) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "qlc":
        return entry
    events = entry.get("data")
    if not isinstance(events, list):
        return entry
    return {**entry, "data": [_event(event, events) for event in events]}


def _event(event: object, events: list[object]) -> object:
    match event:
        case [event_type, dict() as event_filter, active, payload]:
            by_type = _by_type(event_filter)
            if any(_is_of(other, event_type, by_type) for other in events):
                return event
            return [event_type, by_type, active, payload]
        case _:
            return event


def _is_of(event: object, event_type: object, event_filter: RawEntry) -> bool:
    return isinstance(event, list) and event[:2] == [event_type, event_filter]


def _by_type(event_filter: RawEntry) -> RawEntry:
    name = event_filter.get("effect_name")
    if (
        "effect_type" in event_filter
        or not isinstance(name, str)
        or name not in EFFECT_TYPES_BY_NAME
    ):
        return event_filter
    renamed = {"effect_name": "effect_type"}
    by_type = {renamed.get(key, key): event_filter[key] for key in event_filter}
    return {**by_type, "effect_type": EFFECT_TYPES_BY_NAME[name]}
