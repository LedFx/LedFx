"""schema_version 19 -> 20: the last lights that LedFx 2 made for Blenders go.

The page of LedFx 2 made three lights without LEDs for each Blender. Step 19
(blender_parts) moved the effect of such a light into the Blender where that changed no
picture. This step moves the others too, also where the picture changes a little:

- The light has another size, other rows or other groups of LEDs than the one with the
  Blender. The effect draws at the size of the Blender now, and isn't stretched any more.
- The light with the Blender hears only a part of the sound. So does the effect now.
- The light has a brightness of its own. That becomes the brightness of the effect.
- The light is switched off. Its Blender was dark, and shows the light's last effect now.

A light that no Blender shows goes as well. The report says all that, once for each light.

A light stays if anything else names it, or if somebody set it up in a way that a part of
a Blender can't have: _why_it_stays has the list. It is a light like any other then, and
the report says that too. A light that doesn't have the name, the icon and the dummy device
that the page gave it is somebody's own: the step doesn't touch it.
"""

import copy
import logging

from typing_extensions import override

from ledfx.configuration.migrations.blender_parts import (
    CAN_BE_PARTS,
    HEARS_THE_RANGE,
    NUMBERS,
    TWO_DIMENSIONAL,
    IntoBlenders,
    Move,
    RawEntry,
    StoredBlender,
    cannot_be_read,
    config_of,
    device_ids_of,
    dicts,
    every_blender,
    frequencies_of,
    is_off,
    light_shown_by,
    number_in,
    plain,
    sets,
    shape_of,
)
from ledfx.configuration.migrations.report import (
    Cause,
    MigrationReport,
    where_it_failed,
)
from ledfx.names import stored_name_and_id

_LOGGER = logging.getLogger(__name__)

# What a light hears unless somebody chose a part of the sound for it.
_ALL_FREQUENCIES = (20, 15000)

_MOVED = Cause(
    "blender_took_in_its_lights",
    "its Blender took in effects of lights without LEDs, and can look a little different",
)
_LIT_AGAIN = Cause(
    "blender_can_light_up_again",
    "its Blender could stay dark, as a light without LEDs was switched off. It took in "
    "the effect of that light, so it can light up again, and look a little different",
)
_UNUSED = Cause(
    "unused_light_of_a_blender",
    "LedFx 2 made it for a Blender, and none used it any more",
)

# What names a light, by the section of config.json. Any other section is something too.
_USERS = {
    "venues": "a set of pads uses it",
    "now_playing": "it follows the song that plays",
    "integrations": "an integration uses it",
    "virtuals": "another light uses it",
    "scenes": "an effect in a scene uses it",
    "user_presets": "a preset uses it",
}


def take_in_leftover_lights(raw: RawEntry, report: MigrationReport) -> RawEntry:
    """The step to version 20."""
    migrated = copy.deepcopy(raw)
    _Leftovers(migrated, _blenders_with_lights(migrated), report).run()
    return migrated


def _blenders_with_lights(raw: RawEntry) -> list[StoredBlender]:
    """Those that have "Another light" for a part."""
    blenders: list[StoredBlender] = []
    for stored, light_id, scene, is_now in every_blender(raw):
        parts = dicts(stored.get("parts"))
        shown = {
            name: other_id
            for name, part in parts.items()
            if (other_id := light_shown_by(part))
        }
        if shown:
            blenders.append(
                StoredBlender(stored, parts, shown, light_id, scene, is_now)
            )
    return blenders


class _Leftovers(IntoBlenders):
    _shows_what_is_off = True

    @override
    def run(self) -> None:
        """Look at all before any goes: an effect that goes can show another. A light
        that can't be read stays, and the rest goes on."""
        moves: list[Move] = []
        for light_id, blenders in self._blenders_by_light().items():
            try:
                why = self._why_it_stays(light_id, blenders)
                if why is None:
                    moves.append(self._move(light_id, blenders))
            except Exception as err:  # noqa: BLE001
                why = "LedFx can't read all of it"
                _LOGGER.error("Light %s: %s", light_id, where_it_failed(err))
            if why is not None:
                self._say_that_it_stays(light_id, why)
        self._say_what_changed(moves)
        self._carry_out(moves)

    # -- whether a light can go --

    @override
    def _why_it_stays(self, light_id: str, blenders: list[StoredBlender]) -> str | None:
        """None when it can go. The words go on after "It stays, as"."""
        light = self._lights[light_id]
        config = config_of(light)
        users = {
            blender.light_id: self._lights[blender.light_id]
            for blender in blenders
            if blender.light_id in self._lights
        }
        elsewhere = self._used_elsewhere(light_id)
        if light_id in users:
            return "it has a Blender itself"
        if elsewhere is not None:
            return elsewhere
        looks = [self._look_for(blender, light_id) for blender in blenders]
        if any(
            cannot_be_read(config_of(each), NUMBERS)
            for each in (light, *users.values())
        ) or any(
            look and cannot_be_read(look.config, ("rotate", "brightness"))
            for look in looks
        ):
            return "LedFx can't read all its settings"
        effect_types = {look.type for look in looks if look is not None}
        if "blender" in effect_types:
            return "it has a Blender itself"
        built = effect_types & set(dicts(self._raw.get("effect_definitions")))
        if not effect_types <= CAN_BE_PARTS | built:
            return "LedFx doesn't know its effect"
        if built and self._is_turned_another_way(light_id, blenders):
            return "it is turned another way than its Blender"
        if effect_types & self._effects_that_qlc_waits_for():
            return "QLC+ waits for its effect"
        if number_in(config, "center_offset", 0) and effect_types - TWO_DIMENSIONAL:
            return "it shows its effect shifted"
        heard = frequencies_of(light)
        if (
            heard != _ALL_FREQUENCIES
            and effect_types & (HEARS_THE_RANGE | built)
            and not (users and all(frequencies_of(u) == heard for u in users.values()))
        ):
            return "it hears its own part of the sound"
        if self._is_repeated(light_id, blenders):
            return "a Blender repeats its picture"
        if blenders and not users:
            return self._scene_only_for_blenders(light_id)
        return self._scene_that_changes_it_alone(
            light_id, self._look_now(light_id), users
        )

    def _scene_only_for_blenders(self, light_id: str) -> str | None:
        """Only a preset has the Blender. A scene that changes the light, and otherwise
        only such lights, is there to change that Blender."""
        made_for_blenders = self._blenders_by_light().keys()
        now = self._look_now(light_id)
        for scene in self._scenes:
            entries = dicts(scene.get("virtuals"))
            lights = {other_id for other_id, entry in entries.items() if sets(entry)}
            if lights <= made_for_blenders and self._look_in(scene, light_id) not in (
                None,
                now,
            ):
                return f'the scene "{plain(scene.get("name"))}" changes it'
        return None

    @override
    def _used_elsewhere(self, light_id: str) -> str | None:
        """What names the light or its device, but for the Blenders that show it and the
        scenes that set it. It looks at all of the file: whatever a newer version has
        there counts too."""
        light = self._lights[light_id]
        ids = {light_id, *device_ids_of(light)}
        shown = {
            id(part)
            for blender in self._blenders
            for part in blender.parts.values()
            if light_shown_by(part) == light_id
        }

        def names_it(value: object) -> bool:
            if value is light or id(value) in shown:
                return False
            if isinstance(value, dict):
                return any(names_it(each) for each in (*value, *value.values()))
            if isinstance(value, list):
                return any(names_it(each) for each in value)
            return isinstance(value, str) and value in ids

        for section, value in self._raw.items():
            others = value
            if section == "devices" and isinstance(value, list):
                others = [
                    device
                    for device in value
                    if not isinstance(device, dict) or str(device.get("id")) not in ids
                ]
            elif section == "scenes":
                others = [_without_light(scene, light_id) for scene in self._scenes]
            if names_it(others):
                return _USERS.get(section, "something else uses it")
        return None

    def _is_turned_another_way(
        self, light_id: str, blenders: list[StoredBlender]
    ) -> bool:
        """An effect that somebody built turns with its light, and has no setting to
        make up for another turn."""
        own_turn = int(number_in(config_of(self._lights[light_id]), "rotate", 0))
        return any(own_turn != self._turn_for(each, blenders) for each in blenders)

    def _is_repeated(self, light_id: str, blenders: list[StoredBlender]) -> bool:
        """Whether a Blender of another size fills itself with copies of its picture."""
        own_shape = shape_of(self._lights[light_id])
        return any(
            config_of(blender.parts[name]).get("fit") == "tile"
            for blender in blenders
            if blender.light_id in self._lights
            and shape_of(self._lights[blender.light_id]) != own_shape
            for name in blender.names_of(light_id)
        )

    # -- the report and the log --

    def _say_that_it_stays(self, light_id: str, why: str) -> None:
        cause = Cause(
            "light_of_a_blender_stays",
            f"LedFx 2 made it for a Blender. It stays among your lights, as {why}",
        )
        self._report.add_kept(
            f"virtuals.{light_id}", cause, {"kind": "virtual", "id": light_id}
        )
        light = stored_name_and_id(config_of(self._lights[light_id]), light_id)
        _LOGGER.info("The light %s stays, as %s", plain(light), why)

    def _say_that_it_goes(self, light_id: str) -> None:
        self._report.add_removed(
            f"virtuals.{light_id}", _UNUSED, {"kind": "virtual", "id": light_id}
        )
        light = stored_name_and_id(config_of(self._lights[light_id]), light_id)
        _LOGGER.info("The light %s goes, as no Blender uses it", plain(light))

    def _say_what_changed(self, moves: list[Move]) -> None:
        """Once for each light that has such a Blender, and for each preset of one that
        no light has. A light that goes can have had one too: that one is gone."""
        staying = set(self._lights) - {move.light_id for move in moves}
        # By the id of the light, or by the id() of the preset.
        causes: dict[str | int, Cause] = {}
        for move in moves:
            on_lights = [each for each in move.parts if each[0].light_id in staying]
            in_presets = [each for each in move.parts if each[0].light_id is None]
            if not on_lights and not in_presets:
                self._say_that_it_goes(move.light_id)
            for blender, part in on_lights or in_presets:
                key = blender.light_id or id(blender.stored)
                if part is not None and self._was_off_for(blender, move.light_id):
                    causes[key] = _LIT_AGAIN
                else:
                    causes.setdefault(key, _MOVED)
        for light_id in self._lights:
            if light_id in causes:
                self._report.add_removed(
                    f"virtuals.{light_id}",
                    causes[light_id],
                    {"kind": "virtual", "id": light_id},
                )
        presets = dicts(dicts(self._raw.get("user_presets")).get("blender"))
        for preset_id, preset in presets.items():
            if id(preset) in causes:
                self._report.add_removed(
                    f"user_presets.blender.{preset_id}",
                    causes[id(preset)],
                    {"kind": "user_preset", "id": preset_id, "effect_type": "blender"},
                )

    def _was_off_for(self, blender: StoredBlender, light_id: str) -> bool:
        """Whether the light was off while blender showed it. A scene can switch it on."""
        in_scene = blender.scene and self._look_in(blender.scene, light_id)
        return not in_scene and is_off(self._lights[light_id])


def _without_light(scene: RawEntry, light_id: str) -> RawEntry:
    """scene, but for what it sets on the light itself."""
    entries = scene.get("virtuals")
    if not isinstance(entries, dict):
        return scene
    others = {key: entry for key, entry in entries.items() if key != light_id}
    return {**scene, "virtuals": others}
