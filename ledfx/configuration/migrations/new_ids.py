"""The step to new ids: every stored thing gets an id that never changes.

Until now an id was made from the name a thing had when it was created
("my-scene"), and a device's own virtual was found by having the device's id
or name. From this version an id is a kind and ten characters (ledfx.ids),
and names are only labels.

The step, in this order:
1. A segment on a placeholder device ("gap-...") becomes a gap ("gap"), and
   those devices go, with their virtuals. A light that is called "Gap" has the
   id "gap" and stays a light.
2. Each device, virtual, scene, user preset, playlist and integration gets a
   new id, and everything that names one gets that id instead.
3. Of things of one kind with the same name, all but the first get another.

An id is computed from the old one, so the same file always gives the same
ids: after a save that failed, or a backup put back, nothing that remembers
an id has to learn a new one.

The step is idempotent: an id that has the new form stays. LedFx 2.1.9 can
write in a migrated file; a second run then gives an id only to what it
added.

Entries this step can't read are left as they are, for validation to
quarantine.
"""

import copy
import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, replace

from ledfx.configuration.migrations.new_ids_builtin_presets import is_builtin_preset
from ledfx.configuration.migrations.report import (
    Cause,
    ChangedIds,
    MigrationReport,
    ReportedKind,
    Thing,
    ThingKind,
    id_in_path,
    no_such,
    thing_with_old_id,
)
from ledfx.ids import ID_BITS, IdKind, id_from_number, is_id

GAP = "gap"

# The settings that hold a virtual's id, in every effect that has them: Blender
# and Radial. Found by name, so also in an effect that this LedFx doesn't have.
VIRTUAL_SETTINGS = ("mask", "foreground", "background", "source_virtual")
# What they hold when no virtual is chosen ("unknown" in Radial).
_NO_VIRTUAL = ("", "unknown")

TRACK_TEXT_EFFECT_TYPE = "texter2d"

RawEntry = dict[str, object]


# ---- reading the file ----


def _entries(raw: RawEntry, section: str) -> list[RawEntry]:
    """The entries of a list that have an id."""
    stored = raw.get(section)
    if not isinstance(stored, list):
        return []
    return [
        entry
        for entry in stored
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    ]


def _by_key(holder: RawEntry, section: str) -> dict[str, RawEntry]:
    """The entries of a dict that are dicts, by their key."""
    stored = holder.get(section)
    if not isinstance(stored, dict):
        return {}
    return {
        key: entry
        for key, entry in stored.items()
        if isinstance(key, str) and isinstance(entry, dict)
    }


def _old_id(entry: RawEntry) -> str:
    """The id of an entry from _entries."""
    return str(entry["id"])


def _section(raw: RawEntry, name: str) -> RawEntry:
    section = raw.get(name)
    return section if isinstance(section, dict) else {}


# ---- 1. gaps ----

# "gap" itself is the id of a light called "Gap" until step 2 gives it a new one.
# No device has this id: one made from a name doesn't end in "-".
_GAP_UNTIL_STEP_2 = "gap-"


class _Gaps:
    """Which device ids stand for a gap."""

    def __init__(self, devices: list[RawEntry]) -> None:
        self._device_types: dict[str, object] = {}
        for device in devices:
            self._device_types.setdefault(_old_id(device), device.get("type"))

    def is_placeholder(self, device_id: str) -> bool:
        """Whether a device was made by the matrix editor for a gap."""
        return (
            device_id.startswith("gap-")
            and self._device_types.get(device_id) == "dummy"
        )

    def is_real_device(self, device_id: str) -> bool:
        return device_id in self._device_types and not self.is_placeholder(device_id)

    def is_gap(self, device_id: str, virtual_id: str) -> bool:
        """Whether a segment of virtual_id on device_id is a gap. The matrix
        editor makes exactly "gap-<virtual id>", so that is one even when a
        real device has the id by now."""
        if device_id == f"gap-{virtual_id}":
            return True
        if not device_id.startswith("gap-"):
            return False
        return device_id not in self._device_types or self.is_placeholder(device_id)


def _segments_with_device(virtual: RawEntry) -> Iterator[tuple[list[object], str]]:
    """Each readable segment of a virtual, and the device id it has."""
    segments = virtual.get("segments")
    if not isinstance(segments, list):
        return
    for segment in segments:
        if isinstance(segment, list) and segment and isinstance(segment[0], str):
            yield segment, segment[0]


def _replace_gaps(raw: RawEntry, report: MigrationReport) -> list[str]:
    """Step 1. Returns the ids of the virtuals that went."""
    gaps = _Gaps(_entries(raw, "devices"))
    removed_virtuals: list[str] = []
    for virtual in _entries(raw, "virtuals"):
        virtual_id = _old_id(virtual)
        was_on_a_device = False
        for segment, device_id in _segments_with_device(virtual):
            if gaps.is_gap(device_id, virtual_id):
                segment[0] = _GAP_UNTIL_STEP_2
                if gaps.is_real_device(device_id):
                    was_on_a_device = True
        if was_on_a_device:
            report.add_removed(
                f"virtuals.{id_in_path(virtual_id)}.segments",
                Cause(
                    "became_gap",
                    "gaps of the matrix editor, not the device with the same id",
                ),
                thing_with_old_id("virtual", virtual_id),
            )
    for device in _entries(raw, "devices"):
        if gaps.is_placeholder(_old_id(device)):
            _remove_entry(raw, "devices", "device", device, report)
    for virtual in _entries(raw, "virtuals"):
        device_id = virtual.get("is_device")
        if isinstance(device_id, str) and gaps.is_placeholder(device_id):
            removed_virtuals.append(_old_id(virtual))
            _remove_entry(raw, "virtuals", "virtual", virtual, report)
    _remove_from_scenes(raw, removed_virtuals)
    return removed_virtuals


def _remove_from_scenes(raw: RawEntry, virtual_ids: list[str]) -> None:
    """Not reported: a scene saved from what runs has an entry for every
    virtual, and the report says already that these went."""
    for scene in _by_key(raw, "scenes").values():
        for virtual_id in virtual_ids:
            _section(scene, "virtuals").pop(virtual_id, None)


def _remove_entry(
    raw: RawEntry,
    section: str,
    kind: ReportedKind,
    removed: RawEntry,
    report: MigrationReport,
) -> None:
    stored = raw[section]
    if isinstance(stored, list):
        raw[section] = [entry for entry in stored if entry is not removed]
    report.add_removed(
        f"{section}.{id_in_path(_old_id(removed))}",
        Cause("gap_device", "gaps need no device"),
        thing_with_old_id(kind, _old_id(removed)),
    )


# ---- 2. ids ----


def computed_id(
    kind: IdKind, old_id: str, taken: set[str], effect_type: str = ""
) -> str:
    """The id that replaces old_id: always the same for the same old one,
    unless that is taken. effect_type is a user preset's."""
    attempt = 0
    while True:
        text = "\n".join((kind, effect_type, old_id, str(attempt)))
        digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()
        number = int.from_bytes(digest, "big") >> (len(digest) * 8 - ID_BITS)
        candidate = id_from_number(kind, number)
        if candidate not in taken:
            return candidate
        attempt += 1


class _NewIds:
    """The new ids of one kind."""

    def __init__(self, kind: IdKind, old_ids: list[str], effect_type: str = "") -> None:
        self._taken = {old_id for old_id in old_ids if is_id(kind, old_id)}
        self._by_old_id: dict[str, str] = {}
        # One for each of old_ids, which can hold an id twice.
        self.in_order: list[str] = []
        for old_id in old_ids:
            if is_id(kind, old_id) and old_id not in self._by_old_id:
                new_id = old_id
            else:
                new_id = computed_id(kind, old_id, self._taken, effect_type)
            self._taken.add(new_id)
            self._by_old_id.setdefault(old_id, new_id)
            self.in_order.append(new_id)

    def get(self, old_id: str) -> str | None:
        """The new id of the first thing that had old_id."""
        return self._by_old_id.get(old_id)

    def changed(self) -> dict[str, str]:
        return {old: new for old, new in self._by_old_id.items() if old != new}


class _AllNewIds:
    """The new ids of everything in the file."""

    def __init__(self, raw: RawEntry) -> None:
        self.devices = _NewIds(IdKind.DEVICE, _ids_of(raw, "devices"))
        self.virtuals = _NewIds(IdKind.VIRTUAL, _ids_of(raw, "virtuals"))
        self.integrations = _NewIds(IdKind.INTEGRATION, _ids_of(raw, "integrations"))
        self.scenes = _NewIds(IdKind.SCENE, list(_by_key(raw, "scenes")))
        self.playlists = _NewIds(IdKind.PLAYLIST, list(_by_key(raw, "playlists")))
        self.venues = _NewIds(IdKind.VENUE, list(_by_key(raw, "venues")))
        self.user_presets = {
            effect_type: _NewIds(
                IdKind.USER_PRESET,
                list(_by_key(_section(raw, "user_presets"), effect_type)),
                effect_type,
            )
            for effect_type in _by_key(raw, "user_presets")
        }

    def preset(self, effect_type: object, old_id: str) -> str | None:
        if not isinstance(effect_type, str) or effect_type not in self.user_presets:
            return None
        return self.user_presets[effect_type].get(old_id)

    def changed(self) -> ChangedIds:
        presets = {
            effect_type: new_ids.changed()
            for effect_type, new_ids in self.user_presets.items()
        }
        return {
            "devices": self.devices.changed(),
            "virtuals": self.virtuals.changed(),
            "scenes": self.scenes.changed(),
            "playlists": self.playlists.changed(),
            "integrations": self.integrations.changed(),
            "venues": self.venues.changed(),
            "user_presets": {
                effect_type: changed
                for effect_type, changed in presets.items()
                if changed
            },
        }


def _ids_of(raw: RawEntry, section: str) -> list[str]:
    return [_old_id(entry) for entry in _entries(raw, section)]


def _store_ids(raw: RawEntry, new_ids: _AllNewIds) -> None:
    """Give every entry its new id. Last, since until then the old ones say
    which entry is which."""
    for section, ids in (
        ("devices", new_ids.devices),
        ("virtuals", new_ids.virtuals),
        ("integrations", new_ids.integrations),
    ):
        for entry, new_id in zip(_entries(raw, section), ids.in_order, strict=True):
            entry["id"] = new_id
    _store_keys(raw, "scenes", new_ids.scenes)
    _store_keys(raw, "playlists", new_ids.playlists)
    _store_keys(raw, "venues", new_ids.venues)
    for playlist_id, playlist in _by_key(raw, "playlists").items():
        playlist["id"] = playlist_id
    user_presets = _section(raw, "user_presets")
    for effect_type, ids in new_ids.user_presets.items():
        _store_keys(user_presets, effect_type, ids)


def _store_keys(holder: RawEntry, section: str, new_ids: _NewIds) -> None:
    stored = holder.get(section)
    if isinstance(stored, dict):
        holder[section] = {new_ids.get(key) or key: stored[key] for key in stored}


# ---- 2. what names an id ----


@dataclass(frozen=True)
class _Place:
    """Where a reference is, for the report."""

    path: str
    # By its new id. None for LedFx's own settings.
    thing: Thing | None = None

    def at(self, rest: str) -> "_Place":
        """A place inside this one: rest goes on with the path."""
        return replace(self, path=self.path + rest)


class _References:
    """Replaces each old id that something names by the new one.

    One that names nothing is removed, but for two that stay: a setting of an
    effect, and a segment, without which the pixels of the others would move.
    A scene's preset stays too: without it, the scene would do something else
    than it does now."""

    def __init__(
        self, raw: RawEntry, new_ids: _AllNewIds, report: MigrationReport
    ) -> None:
        self._raw = raw
        self._new = new_ids
        self._report = report

    def _removed(self, place: _Place, cause: Cause) -> None:
        self._report.add_removed(place.path, cause, place.thing)

    def _kept(self, place: _Place, cause: Cause, value: str) -> None:
        self._report.add_kept(place.path, cause, place.thing, value)

    def replace_all(self) -> None:
        self._virtuals()
        self._scenes()
        self._user_presets()
        self._playlists()
        self._settings()
        self._now_playing()
        self._integrations()

    # -- virtuals --

    def _virtuals(self) -> None:
        devices_with_one: set[str] = set()
        virtuals = _entries(self._raw, "virtuals")
        for virtual, new_id in zip(virtuals, self._new.virtuals.in_order, strict=True):
            place = _Place(
                f"virtuals.{id_in_path(_old_id(virtual))}",
                {"kind": "virtual", "id": new_id},
            )
            self._own_device(virtual, place, devices_with_one)
            self._part_of(virtual, place)
            self._segments(virtual, place)
            self._effect(virtual.get("effect"), place.at(".effect"))
            for effect_type, effect in _by_key(virtual, "effects").items():
                self._effect(effect, place.at(f".effects.{id_in_path(effect_type)}"))

    def _own_device(
        self, virtual: RawEntry, place: _Place, devices_with_one: set[str]
    ) -> None:
        """The device whose own virtual this is. One that claims a device
        that is gone, or that has one already, becomes an ordinary one."""
        device_id = virtual.get("is_device")
        if not isinstance(device_id, str) or device_id == "":
            return
        new_id = self._new.devices.get(device_id)
        if new_id is None:
            virtual["is_device"] = False
            self._removed(place.at(".is_device"), no_such("device"))
        elif new_id in devices_with_one:
            virtual["is_device"] = False
            self._removed(
                place.at(".is_device"),
                Cause("second_own_virtual", "another virtual is the device's own"),
            )
        else:
            virtual["is_device"] = new_id
            devices_with_one.add(new_id)

    def _part_of(self, virtual: RawEntry, place: _Place) -> None:
        part_of = virtual.get("part_of")
        if not isinstance(part_of, dict):
            return
        device_id = part_of.get("device_id")
        if not isinstance(device_id, str):
            return
        new_id = self._new.devices.get(device_id)
        if new_id is None:
            del virtual["part_of"]
            self._removed(place.at(".part_of"), no_such("device"))
        else:
            part_of["device_id"] = new_id

    def _segments(self, virtual: RawEntry, place: _Place) -> None:
        unknown_devices: set[str] = set()
        may_be_a_gap = False
        for segment, device_id in _segments_with_device(virtual):
            if device_id == _GAP_UNTIL_STEP_2:
                segment[0] = GAP
                continue
            new_id = self._new.devices.get(device_id)
            if device_id == GAP:
                if new_id is None:
                    continue
                # The light's, as LedFx up to 2.2.1 stores no gap with this id.
                may_be_a_gap = is_id(IdKind.VIRTUAL, _old_id(virtual))
            if new_id is not None:
                segment[0] = new_id
            elif device_id not in unknown_devices:
                unknown_devices.add(device_id)
                self._kept(place.at(".segments"), no_such("device"), device_id)
        if may_be_a_gap:
            # This step ran on the file before, then an older LedFx added the
            # device. That one lit it for these segments too.
            self._removed(
                place.at(".segments"),
                Cause(
                    "became_device",
                    'gaps, or pixels of the device with the id "gap": '
                    "they are the device's now",
                ),
            )

    def _effect(self, effect: object, place: _Place) -> None:
        if isinstance(effect, dict):
            self._effect_settings(effect.get("config"), place.at(".config"))

    def _effect_settings(self, config: object, place: _Place) -> None:
        if not isinstance(config, dict):
            return
        for setting in VIRTUAL_SETTINGS:
            virtual_id = config.get(setting)
            if not isinstance(virtual_id, str):
                continue
            new_id = self._new.virtuals.get(virtual_id)
            if new_id is not None:
                config[setting] = new_id
            elif virtual_id not in _NO_VIRTUAL:
                self._kept(place.at(f".{setting}"), no_such("virtual"), virtual_id)

    # -- scenes, presets and playlists --

    def _scenes(self) -> None:
        for scene_id, scene in _by_key(self._raw, "scenes").items():
            stored = scene.get("virtuals")
            if not isinstance(stored, dict):
                continue
            place = _Place(
                f"scenes.{id_in_path(scene_id)}.virtuals",
                _thing("scene", self._new.scenes, scene_id),
            )
            virtuals: dict[str, object] = {}
            for virtual_id, entry in stored.items():
                entry_place = place.at(f".{id_in_path(virtual_id)}")
                new_id = self._new.virtuals.get(virtual_id)
                if new_id is None:
                    self._removed(entry_place, no_such("virtual"))
                    continue
                if isinstance(entry, dict):
                    self._scene_entry(entry, entry_place)
                virtuals[new_id] = entry
            scene["virtuals"] = virtuals

    def _scene_entry(self, entry: RawEntry, place: _Place) -> None:
        self._effect_settings(entry.get("config"), place.at(".config"))
        preset_id = entry.get("preset")
        if not isinstance(preset_id, str) or preset_id == "":
            return
        effect_type = entry.get("type")
        if is_builtin_preset(effect_type, preset_id):
            return
        new_id = self._new.preset(effect_type, preset_id)
        if new_id is None:
            self._kept(place.at(".preset"), no_such("user_preset"), preset_id)
        else:
            entry["preset"] = new_id

    def _user_presets(self) -> None:
        for effect_type in _by_key(self._raw, "user_presets"):
            presets = _by_key(_section(self._raw, "user_presets"), effect_type)
            for preset_id, preset in presets.items():
                thing = _thing(
                    "user_preset", self._new.user_presets[effect_type], preset_id
                )
                shown_type = id_in_path(effect_type)
                thing["effect_type"] = shown_type
                place = _Place(
                    f"user_presets.{shown_type}.{id_in_path(preset_id)}.config",
                    # Without its effect type, the preset can't be found.
                    thing if shown_type == effect_type else None,
                )
                self._effect_settings(preset.get("config"), place)

    def _playlists(self) -> None:
        for playlist_id, playlist in _by_key(self._raw, "playlists").items():
            stored = playlist.get("items")
            if not isinstance(stored, list):
                continue
            place = _Place(
                f"playlists.{id_in_path(playlist_id)}",
                _thing("playlist", self._new.playlists, playlist_id),
            )
            items: list[object] = []
            for position, item in enumerate(stored):
                scene_id = item.get("scene_id") if isinstance(item, dict) else None
                if not isinstance(scene_id, str):
                    items.append(item)
                    continue
                new_id = self._new.scenes.get(scene_id)
                if new_id is None:
                    self._removed(place.at(f".items[{position}]"), no_such("scene"))
                    continue
                items.append({**item, "scene_id": new_id})
            playlist["items"] = items

    # -- settings --

    def _settings(self) -> None:
        raw = self._raw
        settings = _Place("")
        self._one(raw, "startup_scene_id", "", self._new.scenes, "scene", settings)
        self._one(
            raw, "startup_playlist_id", "", self._new.playlists, "playlist", settings
        )
        silence_scene = _section(raw, "silence_scene")
        self._one(
            silence_scene,
            "scene_id",
            None,
            self._new.scenes,
            "scene",
            settings.at("silence_scene."),
        )

    def _one(
        self,
        holder: RawEntry,
        setting: str,
        none_chosen: str | None,
        new_ids: _NewIds,
        kind: ReportedKind,
        holder_place: _Place,
    ) -> None:
        """A setting that holds one id, or none_chosen."""
        old_id = holder.get(setting)
        if not isinstance(old_id, str) or old_id == "":
            return
        holder[setting] = new_ids.get(old_id) or none_chosen
        if holder[setting] == none_chosen:
            self._removed(holder_place.at(setting), no_such(kind))

    def _now_playing(self) -> None:
        now_playing = _section(self._raw, "now_playing")
        for part in ("gradient", "track_text", "album_art"):
            self._shown_on(_section(now_playing, part), _Place(f"now_playing.{part}"))
        for venue_id, venue in _by_key(self._raw, "venues").items():
            place = _Place(
                f"venues.{id_in_path(venue_id)}",
                _thing("venue", self._new.venues, venue_id),
            )
            self._shown_on(venue, place)
        track_text = _section(now_playing, "track_text")
        preset_id = track_text.get("preset")
        if not isinstance(preset_id, str) or preset_id == "":
            return
        if is_builtin_preset(TRACK_TEXT_EFFECT_TYPE, preset_id):
            return
        new_id = self._new.preset(TRACK_TEXT_EFFECT_TYPE, preset_id)
        track_text["preset"] = new_id or ""
        if new_id is None:
            self._removed(
                _Place("now_playing.track_text.preset"), no_such("user_preset")
            )

    def _shown_on(self, part: RawEntry, place: _Place) -> None:
        stored = part.get("virtual_ids")
        if not isinstance(stored, list) or stored == []:
            return
        virtual_ids: list[object] = []
        for position, virtual_id in enumerate(stored):
            if not isinstance(virtual_id, str):
                virtual_ids.append(virtual_id)
                continue
            new_id = self._new.virtuals.get(virtual_id)
            if new_id is None:
                self._removed(place.at(f".virtual_ids[{position}]"), no_such("virtual"))
            else:
                virtual_ids.append(new_id)
        part["virtual_ids"] = virtual_ids
        if virtual_ids == [] and place.path == "now_playing.gradient":
            # With no virtual in the list, it would go to all of them.
            part["enabled"] = False

    # -- integrations --

    def _integrations(self) -> None:
        integrations = _entries(self._raw, "integrations")
        new_ids = self._new.integrations.in_order
        for integration, new_id in zip(integrations, new_ids, strict=True):
            place = _Place(
                f"integrations.{id_in_path(_old_id(integration))}.data",
                {"kind": "integration", "id": new_id},
            )
            data = integration.get("data")
            if integration.get("type") == "spotify" and isinstance(data, dict):
                integration["data"] = self._spotify_triggers(data, place)
            elif integration.get("type") == "qlc" and isinstance(data, list):
                integration["data"] = self._qlc_events(data, place)
            elif integration.get("type") == "dmx_input":
                # The first version kept the bare list.
                if isinstance(data, dict):
                    data, place = data.get("mappings"), place.at(".mappings")
                if isinstance(data, list):
                    self._dmx_mappings(data, place)

    def _spotify_triggers(self, stored: RawEntry, place: _Place) -> RawEntry:
        """The songs that start a scene, by the scene's id."""
        triggers: RawEntry = {}
        for scene_id, songs in stored.items():
            new_id = self._new.scenes.get(scene_id)
            if new_id is None:
                self._removed(place.at(f".{id_in_path(scene_id)}"), no_such("scene"))
            else:
                triggers[new_id] = songs
        return triggers

    def _qlc_events(self, stored: list[object], place: _Place) -> list[object]:
        """[type, filter, active, payload] each, with the scene in the filter.
        An older LedFx could store the scene's name there, and never sent
        that event. When another has the same scene's id, that one worked,
        and the one with the name goes."""
        events: list[object] = []
        with_id = [
            (event_type, self._new.scenes.get(scene))
            for event_type, scene in map(_scene_of_event, stored)
            if scene is not None and self._new.scenes.get(scene) is not None
        ]
        for position, event in enumerate(stored):
            event_type, scene = _scene_of_event(event)
            if scene is None:
                events.append(event)
                continue
            new_id = self._new.scenes.get(scene)
            if new_id is None:
                new_id = self._new_id_of_scene_called(scene)
                if (event_type, new_id) in with_id:
                    continue
            if new_id is None:
                self._removed(place.at(f"[{position}]"), no_such("scene"))
            else:
                events.append(_with_scene(event, new_id))
        return events

    def _dmx_mappings(self, stored: list[object], place: _Place) -> None:
        """The virtual or the venue a mapping controls, also in what is
        stored for its other types. No LedFx before this step had the
        integration, but whoever tried the branch it came from has mappings."""
        for position, mapping in enumerate(stored):
            if not isinstance(mapping, dict):
                continue
            at = place.at(f"[{position}].")
            self._one(mapping, "virtual_id", "", self._new.virtuals, "virtual", at)
            self._one(mapping, "venue_id", "", self._new.venues, "venue", at)
            for target in _by_key(mapping, "_type_field_cache").values():
                for setting, new_ids in (
                    ("virtual_id", self._new.virtuals),
                    ("venue_id", self._new.venues),
                ):
                    old_id = target.get(setting)
                    if isinstance(old_id, str) and old_id:
                        target[setting] = new_ids.get(old_id) or ""

    def _new_id_of_scene_called(self, name: str) -> str | None:
        for scene_id, scene in _by_key(self._raw, "scenes").items():
            if scene.get("name") == name:
                return self._new.scenes.get(scene_id)
        return None


def _thing(kind: ThingKind, new_ids: _NewIds, old_id: str) -> Thing:
    return {"kind": kind, "id": new_ids.get(old_id) or old_id}


def _scene_of_event(event: object) -> tuple[str, str | None]:
    """The type of a QLC+ event, and the scene its filter has. None for a
    filter with no scene, and for a damaged event."""
    match event:
        case [str() as event_type, dict() as event_filter, _active, dict()]:
            scene = event_filter.get("scene_id")
            return event_type, scene if isinstance(scene, str) and scene else None
        case _:
            return "", None


def _with_scene(event: object, scene_id: str) -> object:
    match event:
        case [event_type, dict() as event_filter, active, payload]:
            return [event_type, {**event_filter, "scene_id": scene_id}, active, payload]
        case _:
            return event


def _list_lights_to_retract(raw: RawEntry, old_virtual_ids: list[str]) -> None:
    """Home Assistant has a light for each old virtual id. The integration
    removes those (pending_retractions)."""
    if old_virtual_ids == []:
        return
    for integration in _entries(raw, "integrations"):
        if integration.get("type") != "mqtt_hass":
            continue
        stored = integration.get("data")
        data = stored if isinstance(stored, dict) else {}
        listed = data.get("pending_retractions")
        pending = list(listed) if isinstance(listed, list) else []
        pending += [old_id for old_id in old_virtual_ids if old_id not in pending]
        integration["data"] = {**data, "pending_retractions": pending}


# ---- 3. names ----


class _Named:
    """Something with a name."""

    def __init__(self, kind: ReportedKind, new_id: str, holder: RawEntry) -> None:
        self.kind: ReportedKind = kind
        self.id = new_id
        # What holds "name": the entry itself, or its config.
        self._holder = holder

    @property
    def name(self) -> str:
        return str(self._holder["name"])

    def rename(self, new_name: str, report: MigrationReport) -> None:
        report.add_renamed(self.kind, self.id, self.name, new_name)
        self._holder["name"] = new_name


def _named(kind: ReportedKind, new_id: str, holder: object) -> list[_Named]:
    """The thing that holder names, if it has a name that can be read."""
    if not isinstance(holder, dict):
        return []
    name = holder.get("name")
    if not isinstance(name, str) or _comparable(name) == "":
        return []
    return [_Named(kind, new_id, holder)]


def _comparable(name: str) -> str:
    """As ledfx.names compares names."""
    return name.strip().casefold()


def _free_name(name: str, taken: set[str]) -> str:
    """ "Name (2)", or the first number that nothing has."""
    number = 2
    while _comparable(f"{name.strip()} ({number})") in taken:
        number += 1
    return f"{name.strip()} ({number})"


def _make_names_unique(raw: RawEntry, report: MigrationReport) -> None:
    devices = _named_by_config(raw, "devices", "device")
    _rename_devices_and_virtuals(raw, devices, report)
    _rename_repeats(_named_by_config(raw, "integrations", "integration"), report)
    _rename_repeats(_named_by_key(raw, "scenes", "scene"), report)
    _rename_repeats(_named_by_key(raw, "playlists", "playlist"), report)
    user_presets = _section(raw, "user_presets")
    for effect_type in user_presets:
        _rename_repeats(_named_by_key(user_presets, effect_type, "user_preset"), report)


def _named_by_config(raw: RawEntry, section: str, kind: ReportedKind) -> list[_Named]:
    return [
        named
        for entry in _entries(raw, section)
        for named in _named(kind, _old_id(entry), entry.get("config"))
    ]


def _named_by_key(holder: RawEntry, section: str, kind: ReportedKind) -> list[_Named]:
    return [
        named
        for key, entry in _by_key(holder, section).items()
        for named in _named(kind, key, entry)
    ]


def _rename_repeats(things: list[_Named], report: MigrationReport) -> None:
    taken = {_comparable(thing.name) for thing in things}
    seen: set[str] = set()
    for thing in things:
        if _comparable(thing.name) in seen:
            thing.rename(_free_name(thing.name, taken), report)
            taken.add(_comparable(thing.name))
        seen.add(_comparable(thing.name))


def _rename_devices_and_virtuals(
    raw: RawEntry, devices: list[_Named], report: MigrationReport
) -> None:
    """A device and its own virtual with the same name keep one name: when
    either has to change, both do. Own virtuals come before the others, so
    that a device's keeps the name."""
    device_of_virtual: dict[str, str] = {}
    for entry in _entries(raw, "virtuals"):
        device_id = entry.get("is_device")
        if isinstance(device_id, str) and device_id != "":
            device_of_virtual[_old_id(entry)] = device_id
    device_by_id = {device.id: device for device in devices}
    virtuals = _named_by_config(raw, "virtuals", "virtual")
    own = [virtual for virtual in virtuals if virtual.id in device_of_virtual]
    others = [virtual for virtual in virtuals if virtual.id not in device_of_virtual]
    own_by_device = {device_of_virtual[virtual.id]: virtual for virtual in own}
    taken = {_comparable(thing.name) for thing in [*devices, *virtuals]}

    seen: set[str] = set()
    for device in devices:
        if _comparable(device.name) in seen:
            _rename_pair(device, own_by_device.get(device.id), taken, report)
        seen.add(_comparable(device.name))

    seen = set()
    for virtual in [*own, *others]:
        if _comparable(virtual.name) in seen:
            device_id = device_of_virtual.get(virtual.id, "")
            _rename_pair(virtual, device_by_id.get(device_id), taken, report)
        seen.add(_comparable(virtual.name))


def _rename_pair(
    thing: _Named, partner: _Named | None, taken: set[str], report: MigrationReport
) -> None:
    """Rename thing, and partner too when it has the same name."""
    new_name = _free_name(thing.name, taken)
    if partner is not None and _comparable(partner.name) == _comparable(thing.name):
        partner.rename(new_name, report)
    thing.rename(new_name, report)
    taken.add(_comparable(new_name))


# ---- silence_scene_recovery.json ----


def recovery_with_new_ids(snapshot: object, ids: ChangedIds) -> object:
    """What the silence scene keeps in its own file, to put back when the
    sound returns (ledfx.silence_scene), with the ids the step gave. Ids it
    didn't change stay, so doing this twice is doing it once."""
    if not isinstance(snapshot, dict):
        return snapshot
    migrated = copy.deepcopy(snapshot)
    virtuals = migrated.get("virtuals")
    if isinstance(virtuals, dict):
        migrated["virtuals"] = {
            ids["virtuals"].get(virtual_id, virtual_id): saved
            for virtual_id, saved in virtuals.items()
        }
        for saved in _by_key(migrated, "virtuals").values():
            effect_config = _section(saved, "effect_config")
            for setting in VIRTUAL_SETTINGS:
                _replace_changed(effect_config, setting, ids["virtuals"])
    _replace_changed(migrated, "silence_scene_id", ids["scenes"])
    playlist = _section(migrated, "playlist")
    _replace_changed(playlist, "playlist_id", ids["playlists"])
    items = playlist.get("runtime_items")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                _replace_changed(item, "scene_id", ids["scenes"])
    return migrated


def _replace_changed(holder: RawEntry, setting: str, changed: dict[str, str]) -> None:
    old_id = holder.get(setting)
    if isinstance(old_id, str) and old_id in changed:
        holder[setting] = changed[old_id]


# ---- the step ----


def give_new_ids(raw: RawEntry, report: MigrationReport) -> RawEntry:
    migrated = copy.deepcopy(raw)
    removed_virtuals = _replace_gaps(migrated, report)
    new_ids = _AllNewIds(migrated)
    report.ids = new_ids.changed()
    _References(migrated, new_ids, report).replace_all()
    _list_lights_to_retract(migrated, [*removed_virtuals, *report.ids["virtuals"]])
    _store_ids(migrated, new_ids)
    _make_names_unique(migrated, report)
    return migrated
