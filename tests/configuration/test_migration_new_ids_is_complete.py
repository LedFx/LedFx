"""The step to new ids changes everything that names something. The models say
what that is, so a setting that can hold an id and that the step doesn't
know fails here."""

import re
from collections.abc import Iterable, Iterator
from types import UnionType
from typing import Annotated, Literal, NamedTuple, Union, get_args, get_origin

import pytest
from pydantic import BaseModel

from ledfx.configuration.fields import FromSource
from ledfx.configuration.migrations.new_ids import VIRTUAL_SETTINGS, give_new_ids
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import LedFxConfig
from ledfx.ids import IdKind, is_id
from tests.configuration.model_schema import _registry_by_kind

KIND_OF_SOURCE = {
    "devices": IdKind.DEVICE,
    "virtuals": IdKind.VIRTUAL,
    "scenes": IdKind.SCENE,
    "playlists": IdKind.PLAYLIST,
}

# In a path: every value of a list or dict, and every key of a dict.
EACH = "*"
KEYS = "<keys>"

# Ids in fields that are plain text, or have no type of their own.
IDS_IN_PLAIN_TEXT = {
    "devices.*.id": IdKind.DEVICE,
    "virtuals.*.id": IdKind.VIRTUAL,
    "virtuals.*.segments.*.0": IdKind.DEVICE,
    "integrations.*.id": IdKind.INTEGRATION,
    "scenes.<keys>": IdKind.SCENE,
    "scenes.*.virtuals.*.preset": IdKind.USER_PRESET,
    "playlists.<keys>": IdKind.PLAYLIST,
    "venues.<keys>": IdKind.VENUE,
    "playlists.*.id": IdKind.PLAYLIST,
    "user_presets.*.<keys>": IdKind.USER_PRESET,
    "now_playing.track_text.preset": IdKind.USER_PRESET,
}

# Where the settings of an effect are stored.
EFFECT_CONFIGS = (
    "virtuals.*.effect.config",
    "virtuals.*.effects.*.config",
    "scenes.*.virtuals.*.config",
    "user_presets.blender.*.config",
)

NOT_AN_ID_OF_OURS = {
    "audio.audio_device_id": "a sound card's, worked out from its name",
    "audio.audio_device_name": "a sound card",
    "devices.*.hub_id": "a later step makes hubs, with an id of the new form",
    "hubs.*.bridge_id": "a Hue bridge's own",
    "hubs.*.id": "a later step makes hubs, with an id of the new form",
    "devices.*.hardware_id": "from its maker: a MAC address, say",
    "instance_id": "this LedFx, for Sendspin",
    "melbank_collection.*.id": "nothing names a melbank",
    "song_moments.*.id": "a later step makes them, with an id of the new form",
    "song_moments.*.song_id": "Spotify's",
    "scenes.*.scene_image": "a picture",
    "scenes.*.scene_midiactivate": "a button of a MIDI controller",
    "scenes.*.scene_payload": "what the user sends to scene_puturl",
    "scenes.*.scene_puturl": "an address of the user's",
    "scenes.*.scene_tags": "words",
    "user_presets": "the presets by effect type; their own ids are above",
}

IDS_OF_HUE = {"hue.entertainment_id", "hue.hue_application_id"}

# What each integration keeps in its data.
IDS_IN_INTEGRATION_DATA = {
    "spotify": "its keys are scenes",
    "qlc": "a scene in the filter of an event",
    "dmx_input": "the virtual that a mapping controls",
    "mqtt": None,
    "mqtt_hass": None,
    "wled_audio_sync": None,
    "music_assistant": None,
    "osc_control": None,  # newer than the step
}


class IdField(NamedTuple):
    path: tuple[str, ...]
    kind: IdKind


def typed_ids(
    annotation: object, metadata: Iterable[object], path: tuple[str, ...]
) -> Iterator[IdField]:
    """The fields below path whose type says they hold an id."""
    for item in metadata:
        if isinstance(item, FromSource) and item.name in KIND_OF_SOURCE:
            yield IdField(path, KIND_OF_SOURCE[item.name])
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        for name, field in annotation.model_fields.items():
            yield from typed_ids(field.annotation, field.metadata, (*path, name))
    origin, arguments = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        yield from typed_ids(arguments[0], arguments[1:], path)
    elif origin in (Union, UnionType):
        for argument in arguments:
            yield from typed_ids(argument, (), path)
    elif origin in (list, tuple, set, frozenset):
        for argument in arguments:
            yield from typed_ids(argument, (), (*path, EACH))
    elif origin is dict:
        yield from typed_ids(arguments[0], (), (*path, KEYS))
        yield from typed_ids(arguments[1], (), (*path, EACH))
    else:
        assert origin in (None, Literal), f"{annotation} at {path}"


SUGGESTS_AN_ID = re.compile(r"^id$|_ids?$|preset|virtual|scene|playlist|device")


def holds_text(annotation: object) -> bool:
    """Whether a field can be text, but not one of a fixed set."""
    if get_origin(annotation) is Literal:
        return False
    return annotation is str or any(map(holds_text, get_args(annotation)))


def texts_that_suggest_an_id(
    model: type[BaseModel], path: tuple[str, ...] = ()
) -> Iterator[str]:
    """The fields whose name suggests an id but whose type doesn't say so."""
    typed = {field.path for field in typed_ids(model, (), path)}
    for name, field in model.model_fields.items():
        here = (*path, name)
        for inner, inner_path in models_in(field.annotation, here):
            yield from texts_that_suggest_an_id(inner, inner_path)
        is_typed = any(known[: len(here)] == here for known in typed)
        if (
            SUGGESTS_AN_ID.search(name)
            and holds_text(field.annotation)
            and not is_typed
        ):
            yield ".".join(here)


def models_in(
    annotation: object, path: tuple[str, ...]
) -> Iterator[tuple[type[BaseModel], tuple[str, ...]]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation, path
    below = (*path, EACH) if get_origin(annotation) in (list, tuple, dict) else path
    for argument in get_args(annotation):
        yield from models_in(argument, below)


def values_at(value: object, path: tuple[str, ...]) -> list[object]:
    """What is at path in a config. A part that isn't there gives nothing."""
    if path == ():
        return [value]
    first, rest = path[0], path[1:]
    below: list[object]
    if isinstance(value, dict):
        if first == KEYS:
            below = list(value)
        elif first == EACH:
            below = list(value.values())
        else:
            below = [value[first]] if first in value else []
    elif isinstance(value, list):
        below = value if first == EACH else [value[int(first)]]
    else:
        below = []
    return [found for part in below for found in values_at(part, rest)]


def blender_on_v() -> dict[str, object]:
    """An effect with the virtual "v" in every setting that can hold one. Each
    is a new one, so a place that the step misses keeps its old ids."""
    return {"type": "blender", "config": dict.fromkeys(VIRTUAL_SETTINGS, "v")}


def config_with_every_id() -> dict[str, object]:
    """One of everything, and an old id in every setting that can hold one."""
    return {
        "devices": [{"id": "d", "type": "e131", "config": {"name": "D"}}],
        "virtuals": [
            {
                "id": "v",
                "config": {"name": "V"},
                "segments": [["d", 0, 1, False]],
                "is_device": "d",
                "part_of": {"device_id": "d", "part": None},
                "effect": blender_on_v(),
                "effects": {"blender": blender_on_v()},
            }
        ],
        "scenes": {
            "s": {
                "name": "S",
                "virtuals": {"v": {"preset": "u", **blender_on_v()}},
            }
        },
        "playlists": {"p": {"id": "p", "name": "P", "items": [{"scene_id": "s"}]}},
        "user_presets": {
            "blender": {"u": {"name": "U", "config": blender_on_v()["config"]}},
            "texter2d": {"t": {"name": "T", "config": {}}},
        },
        "integrations": [{"id": "i", "type": "qlc", "config": {"name": "I"}}],
        "venues": {"n": {"name": "N", "virtual_ids": ["v"]}},
        "startup_scene_id": "s",
        "startup_playlist_id": "p",
        "silence_scene": {"scene_id": "s"},
        "now_playing": {
            "gradient": {"virtual_ids": ["v"]},
            "track_text": {"virtual_ids": ["v"], "preset": "t"},
            "album_art": {"virtual_ids": ["v"]},
        },
    }


@pytest.fixture(scope="module")
def migrated() -> dict[str, object]:
    return give_new_ids(config_with_every_id(), MigrationReport())


ALL_IDS = [
    *typed_ids(LedFxConfig, (), ()),
    *(
        IdField(tuple(path.split(".")), kind)
        for path, kind in IDS_IN_PLAIN_TEXT.items()
    ),
    *(
        IdField((*path.split("."), setting), IdKind.VIRTUAL)
        for path in EFFECT_CONFIGS
        for setting in VIRTUAL_SETTINGS
    ),
]


@pytest.mark.parametrize("field", ALL_IDS, ids=lambda field: ".".join(field.path))
def test_every_setting_that_holds_an_id_gets_the_new_one(
    migrated: dict[str, object], field: IdField
) -> None:
    found = values_at(migrated, field.path)
    assert found, "config_with_every_id has nothing here"
    for value in found:
        assert isinstance(value, str)
        assert is_id(field.kind, value)


def test_every_text_that_may_hold_an_id_is_known() -> None:
    suspects = set(texts_that_suggest_an_id(LedFxConfig))
    assert suspects - IDS_IN_PLAIN_TEXT.keys() == NOT_AN_ID_OF_OURS.keys()


def plugin_models(kind: str) -> list[tuple[str, type[BaseModel]]]:
    return [(name, plugin.config_model()) for name, plugin in _registry_by_kind()[kind]]


# No config from before the step can have one of these.
NEWER_THAN_THE_STEP = {"another_light", "wled_audio_sync"}


def test_the_settings_of_effects_that_hold_a_virtual_are_known() -> None:
    """The step finds them by name, so no other effect may use one of the
    names for something else."""
    for effect_type, model in plugin_models("effects"):
        if effect_type in NEWER_THAN_THE_STEP:
            continue
        typed = {field.path for field in typed_ids(model, (), ())}
        named = {(name,) for name in model.model_fields if name in VIRTUAL_SETTINGS}
        assert typed == named, effect_type


@pytest.mark.parametrize("kind", ["devices", "integrations"])
def test_no_device_or_integration_has_a_setting_with_an_id(kind: str) -> None:
    for plugin_type, model in plugin_models(kind):
        if plugin_type not in NEWER_THAN_THE_STEP:
            assert list(typed_ids(model, (), ())) == [], plugin_type


def test_the_text_settings_of_plugins_that_suggest_an_id_are_not_ours() -> None:
    suspects = {
        f"{plugin_type}.{name}"
        for kind in ("effects", "devices", "integrations")
        for plugin_type, model in plugin_models(kind)
        for name in texts_that_suggest_an_id(model)
    }
    assert suspects == IDS_OF_HUE


def test_the_data_of_every_integration_is_known() -> None:
    integrations = {name for name, _plugin in _registry_by_kind()["integrations"]}
    assert integrations == IDS_IN_INTEGRATION_DATA.keys()
