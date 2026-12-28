"""schema_version 18 -> 19: a Blender runs its mask, foreground and background itself.

Until now each was the id of a light, in a setting of the Blender. Now each is a part:
an effect in "parts", beside the Blender's type and config. The step does two things.

1. Every id becomes the part "Another light", which shows that light. That changes no
   picture. It is done wherever a Blender is stored: on the lights, as an effect they
   had before, in scenes, in the user's presets, and in the silence scene's own file.
2. The page of LedFx 2 made a light without LEDs for each of the three. The effect of
   such a light moves into the Blender and the light goes, where the picture stays the
   same. With the same size, rows and groups of LEDs, an effect draws the same in both
   places; _why_it_stays has the rest. Where the light can't go, it stays as it is, the
   Blender shows it as "Another light", and the log says why. The report doesn't, as
   nothing looks different. A light that somebody made or renamed stays too.

What a scene had set on such a light is the part in that scene's Blender. A preset, and
a scene that doesn't set the light, get what the light has now.

A second run finds no ids in settings, and so changes nothing: it never takes away a
light that somebody chose for "Another light" later.

The next step (leftover_blender_lights) uses the classes here for the lights that stayed.
"""

import copy
import logging
import math
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from ledfx.configuration.migrations.new_ids import computed_id
from ledfx.configuration.migrations.report import (
    GoneLight,
    MigrationReport,
    where_it_failed,
)
from ledfx.ids import IdKind
from ledfx.names import stored_name_and_id
from ledfx.presets import ledfx_presets

_LOGGER = logging.getLogger(__name__)

RawEntry = dict[str, object]

# The parts of a Blender, and the icon that the page of LedFx 2 (2.0.105 to 2.2.1) gave
# the light that it made for each. It called that "<id of the Blender's light>-mask".
# Since LedFx 3 that page takes the name of the Blender's light.
_ICONS = {
    "mask": "mdi:guy-fawkes-mask",
    "foreground": "mdi:star",
    "background": "mdi:wallpaper",
}
PARTS = tuple(_ICONS)
_BLENDER = "blender"
_ANOTHER_LIGHT = "another_light"
_GAP = "gap"
_RESET = "reset"  # the preset that is every effect's default settings
# The settings of a light that say whether a Blender draws the same without it.
NUMBERS = (
    "rows",
    "grouping",
    "rotate",
    "center_offset",
    "max_brightness",
    "frequency_min",
    "frequency_max",
)

# What the effects were like when this step was made. A light that runs another effect
# than these stays.
#
# They draw rows, turned by their own setting and that of the light. The brightness of
# the light doesn't count for them in a Blender.
TWO_DIMENSIONAL = frozenset(
    {
        "bleep",
        "clone",
        "concentric",
        "digitalrain2d",
        "equalizer2d",
        "flame2d",
        "frontend",
        "game_of_life",
        "gifplayer",
        "imagespin",
        "keybeat2d",
        "noise2d",
        "number",
        "plasma2d",
        "plasmawled",
        "radial",
        "smoke2d",
        "soap2d",
        "texter2d",
        "waterfall2d",
    }
)
# They hear only the sound between the lowest and highest frequency of the light.
HEARS_THE_RANGE = frozenset(
    {
        "bands",
        "bands_matrix",
        "blocks",
        "drop_pulse",
        "energy",
        "equalizer",
        "equalizer2d",
        "melt_and_sparkle",
        "pitch_spectrum",
        "power",
        "rain",
        "scan_multi",
        "scroll",
        "scroll_plus",
        "spectrum",
        "water",
        "waterfall2d",
        "wavelength",
    }
)
OTHERS = frozenset(
    {
        "bar",
        "blade_power_plus",
        "block_reflections",
        "color_chord",
        "crawler",
        "energy2",
        "fade",
        "filter",
        "fire",
        "glitch",
        "gradient",
        "hierarchy",
        "lava_lamp",
        "magnitude",
        "marching",
        "melt",
        "metro",
        "multi_bar",
        "pixels",
        "rainbow",
        "random_flash",
        "real_strobe",
        "scan",
        "scan_and_flare",
        "single_color",
        "spotlight",
        "strobe",
        "twinklefox",
        "vumeter",
    }
)
CAN_BE_PARTS = TWO_DIMENSIONAL | HEARS_THE_RANGE | OTHERS


class _Look(NamedTuple):
    """An effect and its settings."""

    type: str
    config: RawEntry


# What a scene shows on a light that it stops or makes black.
_BLACK = _Look("single_color", {"color": "#000000"})


def give_blenders_parts(raw: RawEntry, report: MigrationReport) -> RawEntry:
    """The step to version 19."""
    migrated = copy.deepcopy(raw)
    blenders = _name_other_lights(migrated)
    IntoBlenders(migrated, blenders, report).run()
    return migrated


def recovery_with_parts(
    snapshot: object, gone: Mapping[str, GoneLight], turns: Mapping[str, int]
) -> object:
    """What the silence scene keeps in its own file, to put back when the sound
    returns (ledfx.silence_scene), changed as the step changed config.json. gone has
    the lights that went, from its report, and turns the "rotate" of each light there
    is."""
    if not isinstance(snapshot, dict):
        return snapshot
    migrated = copy.deepcopy(snapshot)
    # It lacks a light that somebody changed in the silence: that stays as it is now.
    saved_lights = dicts(migrated.get("virtuals"))
    for light_id, saved in saved_lights.items():
        config = saved.get("effect_config")
        if saved.get("effect_type") != _BLENDER or not isinstance(config, dict):
            continue
        parts = {**dicts(saved.get("effect_parts")), **_take_lights_out(config)}
        for name, part in list(parts.items()):
            other_id = light_shown_by(part)
            if other_id not in gone:
                continue
            other = saved_lights.get(other_id)
            last = _look_of(gone[other_id].effect)
            shows_when_off = gone[other_id].shows_when_off
            if other is None:
                look = last
            elif other.get("active") is False and not shows_when_off:
                look = None
            else:
                look = _look(other.get("effect_type"), other.get("effect_config"))
                if look is None and shows_when_off:
                    look = last
            if look is None:
                del parts[name]
            else:
                turn = gone[other_id].turn - turns.get(light_id, 0)
                parts[name] = _part(look, turn, gone[other_id].brightness)
        _store_parts(saved, "effect_parts", parts)
    if saved_lights:
        migrated["virtuals"] = {
            light_id: saved
            for light_id, saved in migrated["virtuals"].items()
            if light_id not in gone
        }
    return migrated


# ---- 1. an id becomes "Another light" ----


@dataclass(frozen=True)
class StoredBlender:
    """A Blender that is stored somewhere, and had ids in its settings."""

    stored: RawEntry  # has its type, config and parts
    parts: dict[str, RawEntry]
    shown: Mapping[str, str]  # those ids, by the name of the part
    light_id: str | None = None  # None for a preset
    scene: RawEntry | None = None
    is_now: bool = False  # the effect that the light has now
    # The user's preset that an entry of a scene has its settings from. parts are then
    # what the scene shows.
    preset: RawEntry | None = None

    def names_of(self, other_id: str) -> list[str]:
        """The parts that showed a light."""
        return [name for name in PARTS if self.shown.get(name) == other_id]


class BlenderPlace(NamedTuple):
    """Where a Blender is stored. The fields are those of StoredBlender."""

    stored: RawEntry
    light_id: str | None = None
    scene: RawEntry | None = None
    is_now: bool = False


def every_blender(raw: RawEntry) -> Iterator[BlenderPlace]:
    """On the lights, also as an effect that they had before, in scenes and in the
    user's presets."""
    for light_id, light in _lights(raw).items():
        effect = light.get("effect")
        if isinstance(effect, dict) and _is_blender(effect):
            yield BlenderPlace(effect, light_id, is_now=True)
        for effect_type, before in dicts(light.get("effects")).items():
            if effect_type == _BLENDER:
                yield BlenderPlace(before, light_id)
    for scene in dicts(raw.get("scenes")).values():
        for light_id, entry in dicts(scene.get("virtuals")).items():
            if _is_blender(entry):
                yield BlenderPlace(entry, light_id, scene)
    for preset in _presets_of(raw, _BLENDER).values():
        yield BlenderPlace(preset)


def _name_other_lights(raw: RawEntry) -> list[StoredBlender]:
    """Change raw, and return the Blenders that changed."""
    blenders: list[StoredBlender] = []
    for stored, light_id, scene, is_now in every_blender(raw):
        config = stored.get("config")
        lights = _take_lights_out(config) if isinstance(config, dict) else {}
        if lights:
            stored["parts"] = parts = {**dicts(stored.get("parts")), **lights}
            shown = {name: light_shown_by(part) for name, part in lights.items()}
            blenders.append(
                StoredBlender(stored, parts, shown, light_id, scene, is_now)
            )
    return blenders


def _take_lights_out(config: RawEntry) -> dict[str, RawEntry]:
    """The settings of a Blender lose what is about other lights. Returns the parts
    that show those lights."""
    parts: dict[str, RawEntry] = {}
    for name in PARTS:
        other_id = config.pop(name, None)
        fit = config.pop(f"{name}_stretch", None)
        if isinstance(other_id, str) and other_id:
            parts[name] = {
                "type": _ANOTHER_LIGHT,
                "config": {
                    "virtual_id": other_id,
                    "fit": "tile" if fit == "2d tile" else "stretch",
                },
            }
    return parts


def light_shown_by(part: RawEntry) -> str:
    """The id that an "Another light" has. Empty for another effect."""
    if part.get("type") != _ANOTHER_LIGHT:
        return ""
    config = part.get("config")
    other_id = config.get("virtual_id") if isinstance(config, dict) else None
    return other_id if isinstance(other_id, str) else ""


def _store_parts(holder: RawEntry, key: str, parts: Mapping[str, RawEntry]) -> None:
    if parts:
        holder[key] = parts
    else:
        holder.pop(key, None)


# ---- 2. the lights without LEDs go into their Blenders ----


@dataclass(frozen=True)
class Move:
    """What becomes of the Blenders that showed a light, when it goes."""

    light_id: str
    turn: int  # its "rotate"
    brightness: float  # its own, which an effect with rows had no use for in a Blender
    # The part in place of "Another light" in each. None: nothing was to be seen.
    parts: Sequence[tuple[StoredBlender, RawEntry | None]]


class IntoBlenders:
    # Whether a Blender gets the last effect of a light that is off.
    _shows_what_is_off = False

    def __init__(
        self, raw: RawEntry, blenders: list[StoredBlender], report: MigrationReport
    ) -> None:
        self._raw = raw
        self._blenders = blenders
        self._report = report
        self._lights = _lights(raw)
        self._scenes = list(dicts(raw.get("scenes")).values())
        self._device_types = {
            device_id: device.get("type")
            for device_id, device in _by_id(raw, "devices").items()
        }

    def run(self) -> None:
        """Look at all before any goes: an effect that goes can show another. A light
        that can't be read stays, and the rest goes on."""
        moves: list[Move] = []
        for light_id, blenders in self._blenders_by_light().items():
            if not blenders:
                continue
            try:
                why = self._why_it_stays(light_id, blenders)
                if why is None:
                    moves.append(self._move(light_id, blenders))
                else:
                    self._log_that_it_stays(light_id, why)
            except Exception as err:  # noqa: BLE001
                _LOGGER.error(
                    "Light %s stays beside its Blender: %s",
                    light_id,
                    where_it_failed(err),
                )
        self._carry_out(moves)

    def _carry_out(self, moves: list[Move]) -> None:
        for move in moves:
            _put_into_blenders(move)
            if move.parts:
                _LOGGER.info(
                    "The effect of light %s is in its Blender now", move.light_id
                )
        for blender in self._by_preset_with_own_parts(moves):
            _leave_the_preset(blender)
        for move in moves:
            look = self._look_now(move.light_id)
            if is_off(self._lights[move.light_id]) and not self._shows_what_is_off:
                look = None
            effect: RawEntry | None = None
            if look is not None:
                effect = {"type": look.type, "config": look.config}
            self._report.gone_lights[move.light_id] = GoneLight(
                move.turn, effect, move.brightness, self._shows_what_is_off
            )
        self._remove({move.light_id for move in moves})

    # -- which lights --

    def _blenders_by_light(self) -> dict[str, list[StoredBlender]]:
        """For each light that the page of LedFx 2 made for a Blender, those that show
        it, also those that don't run now. In the order of the file."""
        users: dict[str, list[StoredBlender]] = {
            light_id: []
            for light_id, light in self._lights.items()
            if self._is_made_for_a_blender(light)
        }
        for blender in (*self._blenders, *self._by_preset()):
            for other_id in set(blender.shown.values()):
                if other_id in users:
                    users[other_id].append(blender)
        return users

    def _is_made_for_a_blender(self, light: RawEntry) -> bool:
        """On one dummy device, with the icon and the end of the name that the page gave
        it. _is_named_after looks at the rest of the name."""
        config = config_of(light)
        _made_for, dash, name = str(config.get("name")).rpartition("-")
        if not dash or name not in _ICONS or config.get("icon_name") != _ICONS[name]:
            return False
        device_types = [self._device_types.get(each) for each in device_ids_of(light)]
        return device_types == ["dummy"]

    def _is_named_after(self, light_id: str, blender_id: str) -> bool:
        """Whether the page gave it this name, for the Blender on that light. If not,
        somebody named it, and it is theirs."""
        name = str(config_of(self._lights[light_id]).get("name"))
        made_for = name.rpartition("-")[0]
        if made_for in (blender_id, config_of(self._lights[blender_id]).get("name")):
            return True
        # The id that it had in LedFx 2.
        return computed_id(IdKind.VIRTUAL, made_for, set()) == blender_id

    def _by_preset(self) -> Iterator[StoredBlender]:
        """The Blenders of scenes that have the settings of a user's preset."""
        with_ids = {id(blender.stored): blender for blender in self._blenders}
        for scene in self._scenes:
            for light_id, entry in dicts(scene.get("virtuals")).items():
                preset = self._preset_of(entry) if _is_blender(entry) else None
                if preset is not None and id(preset) in with_ids:
                    has_ids = with_ids[id(preset)]
                    parts = copy.deepcopy(has_ids.parts)
                    yield StoredBlender(
                        entry, parts, has_ids.shown, light_id, scene, preset=preset
                    )

    def _preset_of(self, entry: RawEntry) -> RawEntry | None:
        """The user's preset that an entry of a scene names."""
        effect_type, preset_id = entry.get("type"), entry.get("preset")
        if (
            not isinstance(effect_type, str)
            or not isinstance(preset_id, str)
            or preset_id == _RESET
            or preset_id in ledfx_presets.get(effect_type, {})
        ):
            return None
        return _presets_of(self._raw, effect_type).get(preset_id)

    # -- what a light shows --

    def _look_now(self, light_id: str) -> _Look | None:
        """Its effect, or the last that it had. None if it never had one."""
        light = self._lights[light_id]
        now = _look_of(light.get("effect"))
        if now is not None:
            return now
        last = light.get("last_effect")
        return _look_of(dicts(light.get("effects")).get(str(last)))

    def _look_in(self, scene: RawEntry, light_id: str) -> _Look | None:
        """What a scene shows on a light. None when it leaves the light alone."""
        entry = dicts(scene.get("virtuals")).get(light_id, {})
        action = _action(entry)
        if action in ("stop", "forceblack"):
            return _BLACK
        effect_type = entry.get("type")
        if action != "activate" or not isinstance(effect_type, str):
            return None
        preset_id = entry.get("preset")
        if not isinstance(preset_id, str) or not preset_id:
            return _look_of(entry)
        preset = self._preset_of(entry)
        if preset is not None:
            return _look(effect_type, preset.get("config")) or _Look(effect_type, {})
        built_in = ledfx_presets.get(effect_type, {}).get(preset_id)
        return _Look(effect_type, {} if built_in is None else built_in["config"])

    def _look_for(self, blender: StoredBlender, light_id: str) -> _Look | None:
        """What a light shows while blender does."""
        in_scene = (
            None if blender.scene is None else self._look_in(blender.scene, light_id)
        )
        return in_scene or self._look_now(light_id)

    # -- whether a light can go --

    def _why_it_stays(self, light_id: str, blenders: list[StoredBlender]) -> str | None:
        """None when its effect draws the same in each Blender that shows it."""
        light = self._lights[light_id]
        config = config_of(light)
        users = {
            blender.light_id: self._lights[blender.light_id]
            for blender in blenders
            if blender.light_id in self._lights
        }
        if not users:
            return "no light has that Blender now"
        if light_id in users:
            return "that light has a Blender itself"
        if not any(self._is_named_after(light_id, user_id) for user_id in users):
            return "its name isn't the one that the page of LedFx 2 gave it"
        elsewhere = self._used_elsewhere(light_id)
        if elsewhere is not None:
            return elsewhere
        looks = [self._look_for(blender, light_id) for blender in blenders]
        if any(
            cannot_be_read(config_of(each), NUMBERS)
            for each in (light, *users.values())
        ) or any(look and cannot_be_read(look.config, ("rotate",)) for look in looks):
            return "one of the settings can't be read"
        effect_types = {look.type for look in looks if look is not None}
        if not effect_types <= CAN_BE_PARTS:
            return "a Blender can't run its effect itself"
        if effect_types & self._effects_that_qlc_waits_for():
            return "QLC+ waits for its effect"
        now = self._look_now(light_id)
        if now and is_off(light) and any(blender.is_now for blender in blenders):
            return "that light is switched off"
        shapes = {shape_of(user) for user in users.values()}
        if len(shapes) > 1:
            return "Blenders of different sizes use it"
        if shapes != {shape_of(light)}:
            return "that light has another size, other rows or other groups of LEDs"
        if number_in(config, "center_offset", 0) and effect_types - TWO_DIMENSIONAL:
            return "that light shows its effect shifted"
        if (
            number_in(config, "max_brightness", 1) != 1
            and effect_types - TWO_DIMENSIONAL
        ):
            # It dims last, also what is brighter than an LED can be. The brightness of
            # an effect comes before that.
            return "that light has a brightness of its own"
        heard = frequencies_of(light)
        if effect_types & HEARS_THE_RANGE and any(
            frequencies_of(user) != heard for user in users.values()
        ):
            return "it reacts to other frequencies than a Blender that shows it"
        turns = {number_in(config_of(user), "rotate", 0) for user in users.values()}
        in_preset = any(blender.light_id is None for blender in blenders)
        if in_preset and len(turns) > 1 and effect_types & TWO_DIMENSIONAL:
            return "a preset uses it on lights that are turned in different ways"
        return self._scene_that_changes_it_alone(light_id, now, users)

    def _used_elsewhere(self, light_id: str) -> str | None:
        ids = {light_id, *device_ids_of(self._lights[light_id])}
        if _mentions(self._raw.get("venues"), ids):
            return "a set of pads uses that light"
        now_playing = _section(self._raw, "now_playing")
        if _mentions(now_playing, ids):
            return "Now Playing uses that light"
        if _mentions(self._raw.get("integrations"), ids):
            return "an integration uses that light"
        for other_id, other in self._lights.items():
            if other_id != light_id and not device_ids_of(other).isdisjoint(
                _own_device(self._lights[light_id])
            ):
                return "another light is made of it"
        for config in _effect_configs(self._raw):
            if config.get("source_virtual") == light_id:
                return "another effect shows that light"
        shown_by_us = {
            (id(blender.stored), name)
            for blender in self._blenders
            for name in blender.shown
        }
        for stored in _stored_effects(self._raw):
            for name, part in dicts(stored.get("parts")).items():
                if (
                    light_shown_by(part) == light_id
                    and (id(stored), name) not in shown_by_us
                ):
                    return 'another Blender has it as "Another light"'
        return None

    def _effects_that_qlc_waits_for(self) -> set[object]:
        """QLC+ hears of the effect that a light starts, and not of a Blender's part."""
        return {
            event_filter["effect_type"]
            for integration in _by_id(self._raw, "integrations").values()
            if integration.get("type") == "qlc"
            for event_filter in _filters_of_qlc(integration)
            if isinstance(event_filter.get("effect_type"), str)
        }

    def _scene_that_changes_it_alone(
        self, light_id: str, now: _Look | None, users: Collection[str | None]
    ) -> str | None:
        """A scene that changes it and leaves a Blender that shows it alone changes
        that Blender. One that always shows the same on it changes nothing."""
        looks = {
            index: look
            for index, scene in enumerate(self._scenes)
            if (look := self._look_in(scene, light_id)) is not None
        }
        if all(look == now for look in looks.values()):
            return None
        for index in looks:
            entries = dicts(self._scenes[index].get("virtuals"))
            for user in users:
                if not _sets(entries.get(str(user), {})):
                    scene = plain(self._scenes[index].get("name"))
                    return (
                        f'the scene "{scene}" changes that light, but not '
                        f'"{self._name(str(user))}", which has the Blender'
                    )
        return None

    # -- the change --

    def _move(self, light_id: str, blenders: list[StoredBlender]) -> Move:
        config = config_of(self._lights[light_id])
        own_turn = int(number_in(config, "rotate", 0))
        brightness = number_in(config, "max_brightness", 1)
        parts: list[tuple[StoredBlender, RawEntry | None]] = []
        for blender in blenders:
            look = self._look_for(blender, light_id)
            turn = own_turn - self._turn_for(blender, blenders)
            part = None if look is None else _part(look, turn, brightness)
            parts.append((blender, part))
        return Move(light_id, own_turn, brightness, parts)

    def _by_preset_with_own_parts(self, moves: list[Move]) -> list[StoredBlender]:
        """A preset has what the lights show now. These are the Blenders of scenes
        that name one, and showed something else on the lights."""
        by_preset = {
            id(blender.stored): blender
            for move in moves
            for blender, _part_there in move.parts
            if blender.preset is not None
        }
        return [
            blender
            for blender in by_preset.values()
            if blender.preset is not None
            and blender.parts != dicts(blender.preset.get("parts"))
        ]

    def _turn_for(self, blender: StoredBlender, users: list[StoredBlender]) -> int:
        """How the light of blender is turned. For a preset, how those are that show
        the same light: _why_it_stays has seen to it that it is one way."""
        for user in (blender, *users):
            if user.light_id in self._lights:
                config = config_of(self._lights[user.light_id])
                return int(number_in(config, "rotate", 0))
        return 0

    def _remove(self, gone: Collection[str]) -> None:
        devices = {
            device_id
            for light_id in gone
            for device_id in device_ids_of(self._lights[light_id])
        }
        for light_id, light in self._lights.items():
            if light_id not in gone:
                devices -= device_ids_of(light) | _own_device(light)
        _leave_out(self._raw, "virtuals", gone)
        _leave_out(self._raw, "devices", devices)
        for scene in self._scenes:
            entries = scene.get("virtuals")
            if isinstance(entries, dict):
                for light_id in gone:
                    entries.pop(light_id, None)

    # -- the log --

    def _name(self, light_id: str) -> str:
        return plain(config_of(self._lights[light_id]).get("name"))

    def _log_that_it_stays(self, light_id: str, why: str) -> None:
        light = stored_name_and_id(config_of(self._lights[light_id]), light_id)
        _LOGGER.info("The light %s stays beside its Blender: %s", plain(light), why)


def _put_into_blenders(move: Move) -> None:
    for blender, part in move.parts:
        for name in blender.names_of(move.light_id):
            if part is None:
                del blender.parts[name]
            else:
                blender.parts[name] = part
        if blender.preset is None:
            _store_parts(blender.stored, "parts", blender.parts)


def _leave_the_preset(blender: StoredBlender) -> None:
    """The entry of a scene gets the settings of its preset for itself."""
    assert blender.preset is not None
    del blender.stored["preset"]
    blender.stored["config"] = copy.deepcopy(blender.preset.get("config"))
    _store_parts(blender.stored, "parts", blender.parts)


def _part(look: _Look, turn: int, brightness: float) -> RawEntry:
    """What a light showed, as a part of a Blender on another. turn: how much further
    that light was turned. brightness: that of the light."""
    config = copy.deepcopy(look.config)
    if look.type in TWO_DIMENSIONAL:
        own = int(number_in(config, "rotate", 0))
        turned = (own + turn) % 4
        if turned != own:
            config["rotate"] = turned
    elif brightness != 1:
        config["brightness"] = number_in(config, "brightness", 1) * brightness
    return {"type": look.type, "config": config}


# ---- reading the file ----


def dicts(holder: object) -> dict[str, RawEntry]:
    """The items of a dict that are dicts themselves."""
    if not isinstance(holder, dict):
        return {}
    return {key: value for key, value in holder.items() if isinstance(value, dict)}


def _by_id(raw: RawEntry, section: str) -> dict[str, RawEntry]:
    """The entries of a list. Of two with one id, LedFx runs the first."""
    entries: dict[str, RawEntry] = {}
    stored = raw.get(section)
    for entry in stored if isinstance(stored, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            entries.setdefault(entry["id"], entry)
    return entries


def _lights(raw: RawEntry) -> dict[str, RawEntry]:
    return _by_id(raw, "virtuals")


def _leave_out(raw: RawEntry, section: str, ids: Collection[str]) -> None:
    stored = raw.get(section)
    if isinstance(stored, list):
        raw[section] = [
            entry
            for entry in stored
            if not isinstance(entry, dict) or str(entry.get("id")) not in ids
        ]


def _section(raw: RawEntry, name: str) -> RawEntry:
    section = raw.get(name)
    return section if isinstance(section, dict) else {}


def _presets_of(raw: RawEntry, effect_type: str) -> dict[str, RawEntry]:
    return dicts(_section(raw, "user_presets").get(effect_type))


def config_of(entry: RawEntry) -> RawEntry:
    return _section(entry, "config")


def _is_blender(stored: object) -> bool:
    return isinstance(stored, dict) and stored.get("type") == _BLENDER


def _look(effect_type: object, config: object) -> _Look | None:
    if not isinstance(effect_type, str) or not isinstance(config, dict):
        return None
    return _Look(effect_type, config)


def _look_of(stored: object) -> _Look | None:
    if not isinstance(stored, dict):
        return None
    return _look(stored.get("type"), stored.get("config"))


def _stored_effects(raw: RawEntry) -> Iterator[RawEntry]:
    for light in _lights(raw).values():
        effect = light.get("effect")
        if isinstance(effect, dict):
            yield effect
        yield from dicts(light.get("effects")).values()
    for scene in dicts(raw.get("scenes")).values():
        yield from dicts(scene.get("virtuals")).values()
    for presets in dicts(raw.get("user_presets")).values():
        yield from dicts(presets).values()


def _effect_configs(raw: RawEntry) -> Iterator[RawEntry]:
    """The settings of every effect, and of its parts."""
    for stored in _stored_effects(raw):
        yield config_of(stored)
        for part in dicts(stored.get("parts")).values():
            yield config_of(part)


def _action(entry: RawEntry) -> object:
    """What a scene does with a light. LedFx up to 2.1 didn't write it."""
    if entry.get("action") is not None:
        return entry["action"]
    has_effect = entry.get("type") is not None or entry.get("config") is not None
    return "activate" if has_effect else "ignore"


def _sets(entry: RawEntry) -> bool:
    return _action(entry) in ("activate", "stop", "forceblack")


def is_off(light: RawEntry) -> bool:
    return light.get("active") is False or _look_of(light.get("effect")) is None


def number_in(config: RawEntry, setting: str, default: float) -> float:
    value = config.get(setting)
    if isinstance(value, int | float) and math.isfinite(value):
        return value
    return default


def cannot_be_read(config: RawEntry, settings: Collection[str]) -> bool:
    """Whether one of these is there and is no number. LedFx never stored it so, but
    LedFx can still take it for one, such as "1" for 1."""
    return any(
        config.get(setting) is not None
        and math.isnan(number_in(config, setting, math.nan))
        for setting in settings
    )


def _segments(light: RawEntry) -> Iterator[tuple[str, int]]:
    """The device and the length of each."""
    segments = light.get("segments")
    for segment in segments if isinstance(segments, list) else []:
        match segment:
            case [str() as device_id, int() as start, int() as end, *_]:
                yield device_id, end - start + 1


def device_ids_of(light: RawEntry) -> set[str]:
    return {device_id for device_id, _length in _segments(light)} - {_GAP}


def _own_device(light: RawEntry) -> set[str]:
    """The device whose own light this is."""
    device_id = light.get("is_device")
    return {device_id} if isinstance(device_id, str) and device_id else set()


def shape_of(light: RawEntry) -> tuple[int, float, float]:
    """How many LEDs, in how many rows, and how many show one color."""
    config = config_of(light)
    lengths = [length for _device_id, length in _segments(light)]
    is_copy = config.get("mapping") == "copy"
    count = max(lengths, default=0) if is_copy else sum(lengths)
    return count, number_in(config, "rows", 1), max(1, number_in(config, "grouping", 1))


def frequencies_of(light: RawEntry) -> tuple[float, float]:
    config = config_of(light)
    return (
        number_in(config, "frequency_min", 20),
        number_in(config, "frequency_max", 15000),
    )


def _filters_of_qlc(integration: RawEntry) -> Iterator[RawEntry]:
    events = integration.get("data")
    for event in events if isinstance(events, list) else []:
        match event:
            case [_event_type, dict() as event_filter, *_]:
                yield event_filter


def _mentions(value: object, ids: Collection[str]) -> bool:
    """Whether one of ids is in value, however deep. An id has a form that nothing
    else has."""
    if isinstance(value, dict):
        return any(_mentions(each, ids) for each in (*value, *value.values()))
    if isinstance(value, list):
        return any(_mentions(each, ids) for each in value)
    return isinstance(value, str) and value in ids


def plain(name: object) -> str:
    """A name for the log. Half an emoji can't be written to its file."""
    return str(name).encode("utf-8", "replace").decode("utf-8")
