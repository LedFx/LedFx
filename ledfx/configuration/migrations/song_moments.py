"""schema_version 14 -> 15: the moments of songs that start a scene are LedFx's own.

The Spotify integration kept them in its data, as {scene_id: {trigger_id: [song_id,
song_name, song_position]}}. Now they are in song_moments, each with an id, so
that they don't need Spotify. LedFx 2.2.1 kept them in the scenes, where step 2
leaves them when there is no Spotify integration.

What the data has for a scene stays there without its triggers, as v1 shows it.
So does a trigger that can't be read, as v1 has stored any JSON: it starts nothing,
and the report names it.

An id is computed from the integration or the scene that had the moment, so the same
file always gives the same ids. The step is idempotent: a moment that is there already
isn't added again. An import runs it on every file: v1 exports the moments as triggers,
in a file of the current version.
"""

from typing import NamedTuple

from ledfx.configuration.migrations.report import (
    Cause,
    MigrationReport,
    id_in_path,
    thing_with_old_id,
)
from ledfx.configuration.migrations.v2 import SCENE_FIELDS
from ledfx.ids import IdKind, id_from_place
from ledfx.utils import finite_number

RawEntry = dict[str, object]

_UNREADABLE = Cause(
    "unreadable_song_moment",
    "LedFx can't read at which moment of a song it starts: choose the moment again",
)
# Those of an integration that is switched off or gone did nothing.
_WOKEN = Cause(
    "song_moments_start_again",
    "a scene that you once chose for a moment of a song can start again, whatever"
    " plays the song: remove the moments that you no longer want",
)
_BETWEEN = " - "


class SongOfTrigger(NamedTuple):
    """A trigger as v1 has it, in the words of a SongMoment."""

    song_id: str
    title: str
    artist: str
    position_ms: int | float


def read_trigger(stored: object) -> SongOfTrigger | None:
    """None for what is no [song_id, song_name, song_position] of a song."""
    if not isinstance(stored, list) or len(stored) != 3:
        return None
    song_id, song_name, song_position = stored
    position_ms = finite_number(song_position)
    if (
        not isinstance(song_id, str)
        or not isinstance(song_name, str)
        or position_ms is None
    ):
        return None
    # "Title - Artist", where a title can have a " - " too.
    title, _between, artist = song_name.rpartition(_BETWEEN)
    if not title or not artist:
        title, artist = song_name, ""
    return SongOfTrigger(song_id, title, artist, position_ms)


def song_name_of(title: str, artist: str) -> str:
    """The song_name that read_trigger had these from."""
    return f"{title}{_BETWEEN}{artist}" if artist else title


def trigger_id_of(song_id: object, song_position: object) -> str:
    """The id that v1 has for a moment of a song."""
    return f"{song_id}-{song_position}"


class _Moments:
    """The song_moments that the file gets."""

    def __init__(self, stored: list[object]) -> None:
        self.all = list(stored)
        entries = [moment for moment in stored if isinstance(moment, dict)]
        self._ids = {str(moment.get("id")) for moment in entries}
        # 1000 and 1000.0 are one moment, though v1 has two ids for them.
        self._known = {
            (scene_id, song_id, position_ms)
            for moment in entries
            if isinstance(scene_id := moment.get("scene_id"), str)
            and isinstance(song_id := moment.get("song_id"), str)
            and (position_ms := finite_number(moment.get("position_ms"))) is not None
        }

    def add(self, scene_id: str, song: SongOfTrigger, owner_id: str) -> None:
        """Unless it is there. Two scenes at one moment are two."""
        known = (scene_id, song.song_id, song.position_ms)
        if known in self._known:
            return
        self._known.add(known)
        moment_id = id_from_place(
            IdKind.SONG_MOMENT, owner_id, len(self.all), self._ids
        )
        self._ids.add(moment_id)
        self.all.append({"id": moment_id, "scene_id": scene_id, **song._asdict()})


def give_ledfx_the_song_moments(raw: RawEntry, report: MigrationReport) -> RawEntry:
    integrations = raw.get("integrations", [])
    scenes = raw.get("scenes", {})
    stored = raw.get("song_moments", [])
    if (
        not isinstance(integrations, list)
        or not isinstance(scenes, dict)
        or not isinstance(stored, list)
    ):
        return raw
    moments = _Moments(stored)
    new_integrations: list[object] = list(integrations)
    # Of two scenes at one moment the first starts: that of an integration that is on.
    for index in sorted(
        range(len(integrations)), key=lambda each: not _is_on(integrations[each])
    ):
        if _is_spotify(integrations[index]):
            new_integrations[index] = _without_moments(
                integrations[index], moments, report
            )
    new_scenes = {
        scene_id: _scene_without_moments(str(scene_id), scene, moments, report)
        for scene_id, scene in scenes.items()
    }
    if new_integrations == integrations and new_scenes == scenes:
        return raw
    return {
        **raw,
        "integrations": new_integrations,
        "scenes": new_scenes,
        "song_moments": moments.all,
    }


def _is_on(integration: object) -> bool:
    return isinstance(integration, dict) and integration.get("active") is True


def _is_spotify(integration: object) -> bool:
    return (
        isinstance(integration, dict)
        and integration.get("type") == "spotify"
        and isinstance(integration.get("data"), dict)
    )


def _without_moments(
    integration: RawEntry, moments: _Moments, report: MigrationReport
) -> RawEntry:
    integration_id = str(integration.get("id"))
    path = f"integrations.{id_in_path(integration_id)}"
    data = integration["data"]
    assert isinstance(data, dict)  # _is_spotify
    left: RawEntry = {}
    had_moments = False
    for scene_id, triggers in data.items():
        if not isinstance(triggers, dict):
            left[scene_id] = triggers
            continue
        others: RawEntry = {}
        for trigger_id, trigger in triggers.items():
            song = read_trigger(trigger)
            if song is not None:
                moments.add(scene_id, song, integration_id)
                had_moments = True
                continue
            others[trigger_id] = trigger
            if isinstance(trigger, list):
                report.add_kept(
                    f"{path}.data.{id_in_path(scene_id)}.{id_in_path(trigger_id)}",
                    _UNREADABLE,
                    thing_with_old_id("scene", scene_id),
                )
        left[scene_id] = others
    if had_moments and not _is_on(integration):
        report.add_kept(path, _WOKEN, thing_with_old_id("integration", integration_id))
    return {**integration, "data": left}


def _scene_without_moments(
    scene_id: str, scene: object, moments: _Moments, report: MigrationReport
) -> object:
    """What can't be read stays, for the loader to put into quarantine."""
    if not isinstance(scene, dict):
        return scene
    path = f"scenes.{id_in_path(scene_id)}"
    thing = thing_with_old_id("scene", scene_id)
    left: RawEntry = {}
    for name, value in scene.items():
        song = None if name in SCENE_FIELDS else read_trigger(value)
        if song is not None:
            moments.add(scene_id, song, scene_id)
            continue
        left[name] = value
        if name not in SCENE_FIELDS and isinstance(value, list):
            report.add_kept(f"{path}.{id_in_path(name)}", _UNREADABLE, thing)
    if len(left) < len(scene):
        report.add_kept(path, _WOKEN, thing)
    return left
